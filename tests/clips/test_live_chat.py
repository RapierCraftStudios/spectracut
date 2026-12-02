# SPDX-License-Identifier: AGPL-3.0-or-later
"""Live-chat replay: fetch behind the disk floor, stream-time alignment, spikes, tokens (#458)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from spectracut.clips import live_chat as lc
from spectracut.ingest import proxy
from spectracut.ingest import youtube_source as yt

FIXTURE = Path(__file__).parent / "fixtures" / "live_chat.json"
CHANNEL = "UC" + "a" * 22
VOD = "abc123DEF45"


def budget(tmp_path: Path, free: int = 10**12, floor: int = 0) -> proxy.ProxyBudget:
    usage = SimpleNamespace(free=free)
    return proxy.ProxyBudget(tmp_path / "proxies", 10**12, floor, disk_usage=lambda _p: usage)


class FakeRunner:
    """Stands in for yt-dlp: records argv and writes `content` where -o points, if given."""

    def __init__(self, content: str | None, code: int = 0) -> None:
        self.content, self.code = content, code
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str]) -> tuple[int, str, str]:
        self.calls.append(argv)
        if self.content is not None:
            template = argv[argv.index("-o") + 1]
            Path(template.replace("%(id)s", VOD + ".live_chat.json")).write_text(
                self.content, encoding="utf-8"
            )
        return self.code, "", ""


def recorded() -> str:
    return FIXTURE.read_text(encoding="utf-8")


def messages() -> list[lc.ChatMessage]:
    return lc.parse_chat(recorded().splitlines())


def test_fetch_is_text_only_single_call_and_cleans_up(tmp_path: Path) -> None:
    runner = FakeRunner(recorded())
    b = budget(tmp_path)
    got = lc.fetch_chat(VOD, CHANNEL, runner=runner, budget=b, allowed=[CHANNEL])
    assert got and len(runner.calls) == 1
    argv = runner.calls[0]
    assert argv[0] == "yt-dlp"
    assert "--skip-download" in argv and "--write-subs" in argv
    assert argv[argv.index("--sub-langs") + 1] == "live_chat"
    assert argv[-1] == yt.vod_url(VOD)
    assert not any(a in argv for a in ("-f", "--format", "-x", "--extract-audio"))
    assert list(b.proxy_dir.iterdir()) == []  # the replay text is not kept on the server


def test_fetch_below_free_disk_floor_never_runs_ytdlp(tmp_path: Path) -> None:
    runner = FakeRunner(recorded())
    tight = budget(tmp_path, free=lc.MAX_CHAT_BYTES + 99, floor=100)
    with pytest.raises(proxy.DiskBudgetExceeded):
        lc.fetch_chat(VOD, CHANNEL, runner=runner, budget=tight, allowed=[CHANNEL])
    assert runner.calls == []


def test_fetch_refuses_a_channel_outside_the_allow_list(tmp_path: Path) -> None:
    runner = FakeRunner(recorded())
    with pytest.raises(yt.ChannelNotAllowed):
        lc.fetch_chat(
            VOD, CHANNEL, runner=runner, budget=budget(tmp_path), allowed=["UC" + "b" * 22]
        )
    assert runner.calls == []


def test_offsets_are_stream_time_and_unusable_lines_are_skipped() -> None:
    raw = [json.loads(x) for x in recorded().splitlines() if x.startswith('{"replay')]
    got = messages()
    text_offsets = sorted(
        int(r["replayChatItemAction"]["videoOffsetTimeMsec"]) / 1000
        for r in raw
        if "liveChatTextMessageRenderer" in json.dumps(r)
    )
    assert [m.offset_s for m in got] == text_offsets
    assert len(got) == len(raw) - 1  # the membership action is dropped
    assert all(m.offset_s != 200.0 for m in got)  # ...and the malformed line never raises
    emoji = [m for m in got if m.author == "emo"]
    assert emoji and emoji[0].text == "😂" and emoji[0].offset_s == 305.5


def test_baseline_median_and_mad_and_spike_against_it() -> None:
    sig = lc.chat_signal(messages(), duration_s=600)
    assert sig is not None
    assert sig.baseline_median == pytest.approx(2.0)
    assert sig.baseline_mad == pytest.approx(0.0, abs=1.0)
    assert len(sig.spikes) == 1
    spike = sig.spikes[0]
    assert 300 <= spike.start_s < 310 and spike.end_s <= 340
    assert spike.rate_ratio > 4
    assert spike.moment_s == pytest.approx(spike.start_s - lc.REACTION_LAG_S)


def test_a_uniformly_chatty_stream_has_no_spikes() -> None:
    flat = [lc.ChatMessage(i * 2.0, "u", "gg") for i in range(300)]
    sig = lc.chat_signal(flat, 600)
    assert sig is not None and sig.spikes == []


def test_reaction_tokens_attributed_a_few_seconds_before() -> None:
    sig = lc.chat_signal(messages(), 600)
    assert sig is not None
    names = {t.token for t in sig.tokens}
    assert names >= {"lol", "xd", "clip", "joy", "skull", "bawaal", "maza", "scene", "haha", "op"}
    for t in sig.tokens:
        assert t.moment_s == pytest.approx(max(0.0, t.at_s - lc.REACTION_LAG_S))
    early = lc.find_tokens([lc.ChatMessage(2.0, "u", "LOL")])
    assert early[0].moment_s == 0.0


@pytest.mark.parametrize("text", ["lollipop", "xdr is a radio", "clip itself", "hello", "pagalpan"])
def test_ordinary_words_are_not_reaction_tokens(text: str) -> None:
    assert lc.find_tokens([lc.ChatMessage(10.0, "u", text)]) == []


@pytest.mark.parametrize(
    "runner",
    [
        FakeRunner(None),  # no replay file: the stream has no chat
        FakeRunner("", 0),  # empty file
        FakeRunner(recorded(), 1),  # yt-dlp failed
        FakeRunner("\n".join(recorded().splitlines()[:8])),  # near-empty chat
    ],
    ids=["no-file", "empty", "ytdlp-failed", "near-empty"],
)
def test_absent_or_near_empty_chat_is_none_not_an_error(runner: FakeRunner, tmp_path: Path) -> None:
    assert (
        lc.live_chat_signal(
            VOD, CHANNEL, 600, runner=runner, budget=budget(tmp_path), allowed=[CHANNEL]
        )
        is None
    )


def test_missing_ytdlp_binary_is_none(tmp_path: Path) -> None:
    def broken(argv: list[str]) -> tuple[int, str, str]:
        raise FileNotFoundError("yt-dlp")

    assert (
        lc.live_chat_signal(VOD, CHANNEL, runner=broken, budget=budget(tmp_path), allowed=[CHANNEL])
        is None
    )


def test_recorded_replay_end_to_end_through_the_fake_runner(tmp_path: Path) -> None:
    sig = lc.live_chat_signal(
        VOD, CHANNEL, 600, runner=FakeRunner(recorded()), budget=budget(tmp_path), allowed=[CHANNEL]
    )
    assert sig is not None and sig.message_count == len(messages())
    assert sig.spikes and sig.tokens
    assert any(s.start_s <= t.at_s < s.end_s for s in sig.spikes for t in sig.tokens)
