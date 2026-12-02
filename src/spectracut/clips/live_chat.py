# SPDX-License-Identifier: AGPL-3.0-or-later
"""Live-chat replay as a clip-scoring signal: fetch, stream-time alignment, spikes, tokens (#458).

yt-dlp downloads a stream's chat replay as text (``--skip-download --write-subs --sub-langs
live_chat``); no footage is involved, and the fetch runs behind the free-disk floor. Each replay
line carries ``replayChatItemAction.videoOffsetTimeMsec``, which is stream time.

The signal is relative to the stream's own chat: per-bin message counts give a median and MAD
baseline, and a spike is a run of bins whose robust z-score clears SPIKE_Z. Reaction tokens (LOL,
XD, emoji, "clip it", Hinglish) are attributed to the moment REACTION_LAG_S before the message,
because chat reacts after the event. A stream without chat, or with a near-empty one, gives
``None`` and never raises, so scoring works without it. Nothing here posts or publishes.
"""

from __future__ import annotations

import json
import re
import statistics
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from spectracut.ingest import proxy
from spectracut.ingest.transcript import check_free_floor
from spectracut.ingest.youtube_source import Runner, _run, require_allowed, vod_url

MAX_CHAT_BYTES = 64 * 1024 * 1024  # reserved against the free-disk floor before the fetch
MIN_MESSAGES = 20  # fewer messages than this is "near-empty": no signal
BIN_S = 10.0
SPIKE_Z = 3.5  # robust z-score of a bin's count over the stream median
MIN_SPIKE_COUNT = 5  # a spike bin holds at least this many messages
MAD_SCALE = 1.4826  # MAD to standard deviation for normal data
REACTION_LAG_S = 5.0  # chat reacts a few seconds after the moment

# canonical token -> pattern; ASCII words are bounded so "lollipop" and "xdr" do not match
_TOKEN_PATTERNS: dict[str, re.Pattern[str]] = {
    name: re.compile(pattern, re.IGNORECASE)
    for name, pattern in {
        "lol": r"(?<![a-z])l+o+l+(?![a-z])",
        "lmao": r"(?<![a-z])(?:lmao|lmfao|rofl)(?![a-z])",
        "xd": r"(?<![a-z])x+d+(?![a-z])",
        "clip": r"(?<![a-z])clip (?:it|that)(?![a-z])",
        "haha": r"(?<![a-z])(?:ha){3,}h?(?![a-z])",
        "bawaal": r"(?<![a-z])bawaa+l(?![a-z])",
        "maza": r"(?<![a-z])maza aa gaya(?![a-z])",
        "scene": r"(?<![a-z])kya scene(?![a-z])",
        "pagal": r"(?<![a-z])pagal(?![a-z])",
        "op": r"(?<![a-z])op bhai(?![a-z])",
        "joy": "[\U0001f602\U0001f923]",
        "skull": "\U0001f480",
    }.items()
}


@dataclass(frozen=True)
class ChatMessage:
    offset_s: float
    author: str
    text: str


@dataclass(frozen=True)
class ChatSpike:
    start_s: float
    end_s: float
    count: int
    rate_ratio: float  # messages per bin over the stream's median per bin
    z: float
    moment_s: float  # where the funny moment likely is: start minus the reaction lag


@dataclass(frozen=True)
class ReactionToken:
    token: str
    at_s: float
    moment_s: float


@dataclass(frozen=True)
class ChatSignal:
    message_count: int
    baseline_median: float  # messages per BIN_S bin
    baseline_mad: float
    spikes: list[ChatSpike] = field(default_factory=list)
    tokens: list[ReactionToken] = field(default_factory=list)


def chat_argv(vod_id: str, out_dir: Path | str) -> list[str]:
    """Text-only chat replay download: no media, paced like the listing calls."""
    return [
        "yt-dlp",
        "--skip-download",
        "--write-subs",
        "--sub-langs",
        "live_chat",
        "--sleep-requests",
        "1",
        "-o",
        f"{out_dir}/%(id)s",
        vod_url(vod_id),
    ]


def _runs_text(message: Mapping[str, Any]) -> str:
    parts: list[str] = []
    for run in message.get("runs") or []:
        if not isinstance(run, Mapping):
            continue
        if isinstance(run.get("text"), str):
            parts.append(run["text"])
            continue
        emoji = run.get("emoji")
        if isinstance(emoji, Mapping):
            label = emoji.get("emojiId")
            shortcuts = emoji.get("shortcuts")
            if isinstance(label, str) and not label.startswith("UC"):
                parts.append(label)  # a unicode emoji; custom emoji ids are channel-prefixed
            elif isinstance(shortcuts, list) and shortcuts:
                parts.append(str(shortcuts[0]))
    return "".join(parts)


def parse_chat(lines: Iterable[str]) -> list[ChatMessage]:
    """Stream-time text messages from live_chat.json lines; anything else is skipped."""
    out: list[ChatMessage] = []
    for line in lines:
        try:
            doc = json.loads(line)
            replay = doc["replayChatItemAction"]
            offset_s = int(replay["videoOffsetTimeMsec"]) / 1000.0
            for action in replay.get("actions") or []:
                item = action["addChatItemAction"]["item"]
                renderer = item.get("liveChatTextMessageRenderer")
                if not isinstance(renderer, Mapping):
                    continue  # membership, ticker, paid messages
                author = renderer.get("authorName", {}).get("simpleText", "")
                out.append(ChatMessage(offset_s, str(author), _runs_text(renderer["message"])))
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    out.sort(key=lambda m: m.offset_s)
    return out


def fetch_chat(
    vod_id: str,
    channel_id: str,
    *,
    runner: Runner = _run,
    budget: proxy.ProxyBudget | None = None,
    allowed: Iterable[str] | None = None,
) -> list[ChatMessage] | None:
    """Download and parse a stream's chat replay; None when it has none.

    Raises ChannelNotAllowed for a channel outside SPECTRACUT_YOUTUBE_CHANNELS and
    DiskBudgetExceeded below the free-disk floor, both before yt-dlp runs.
    """
    require_allowed(channel_id, allowed)
    budget = budget or proxy.ProxyBudget.from_env()
    check_free_floor(MAX_CHAT_BYTES, budget)
    with tempfile.TemporaryDirectory(dir=budget.proxy_dir, prefix="chat-") as tmp:
        try:
            code, _out, _err = runner(chat_argv(vod_id, tmp))
        except OSError:  # yt-dlp not installed on this host
            return None
        if code != 0:
            return None
        files = sorted(Path(tmp).glob("*.live_chat.json"))
        if not files or files[0].stat().st_size > MAX_CHAT_BYTES:
            return None
        with files[0].open(encoding="utf-8", errors="replace") as fh:
            return parse_chat(fh) or None


def find_tokens(messages: Iterable[ChatMessage]) -> list[ReactionToken]:
    """Reaction tokens, one per distinct token per message, dated REACTION_LAG_S earlier."""
    found: list[ReactionToken] = []
    for m in messages:
        for name, pattern in _TOKEN_PATTERNS.items():
            if pattern.search(m.text):
                found.append(ReactionToken(name, m.offset_s, max(0.0, m.offset_s - REACTION_LAG_S)))
    return found


def _bin_counts(messages: list[ChatMessage], duration_s: float | None) -> list[int]:
    end = max(duration_s or 0.0, messages[-1].offset_s)
    counts = [0] * (int(end // BIN_S) + 1)
    for m in messages:
        counts[int(max(m.offset_s, 0.0) // BIN_S)] += 1
    return counts


def find_spikes(counts: list[int], median: float, mad: float) -> list[ChatSpike]:
    """Runs of bins whose robust z-score clears SPIKE_Z; the MAD is floored at one message."""
    scale = MAD_SCALE * max(mad, 1.0)
    spikes: list[ChatSpike] = []
    run: list[int] = []

    def close() -> None:
        if not run:
            return
        total = sum(counts[i] for i in run)
        peak = max(counts[i] for i in run)
        start = run[0] * BIN_S
        spikes.append(
            ChatSpike(
                start_s=start,
                end_s=(run[-1] + 1) * BIN_S,
                count=total,
                rate_ratio=total / (len(run) * max(median, 1.0)),
                z=(peak - median) / scale,
                moment_s=max(0.0, start - REACTION_LAG_S),
            )
        )
        run.clear()

    for i, c in enumerate(counts):
        if c >= MIN_SPIKE_COUNT and (c - median) / scale >= SPIKE_Z:
            if run and run[-1] != i - 1:
                close()
            run.append(i)
        else:
            close()
    close()
    return spikes


def chat_signal(
    messages: list[ChatMessage] | None, duration_s: float | None = None
) -> ChatSignal | None:
    """Spikes and reaction tokens against the stream's own baseline; None if near-empty."""
    if not messages or len(messages) < MIN_MESSAGES:
        return None
    ordered = sorted(messages, key=lambda m: m.offset_s)
    counts = _bin_counts(ordered, duration_s)
    median = float(statistics.median(counts))
    mad = float(statistics.median(abs(c - median) for c in counts))
    return ChatSignal(
        message_count=len(ordered),
        baseline_median=median,
        baseline_mad=mad,
        spikes=find_spikes(counts, median, mad),
        tokens=find_tokens(ordered),
    )


def live_chat_signal(
    vod_id: str,
    channel_id: str,
    duration_s: float | None = None,
    *,
    runner: Runner = _run,
    budget: proxy.ProxyBudget | None = None,
    allowed: Iterable[str] | None = None,
) -> ChatSignal | None:
    """Fetch and score a stream's chat; None (never an error) when it has no usable chat."""
    return chat_signal(
        fetch_chat(vod_id, channel_id, runner=runner, budget=budget, allowed=allowed), duration_s
    )
