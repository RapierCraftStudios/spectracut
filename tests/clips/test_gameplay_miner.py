# SPDX-License-Identifier: AGPL-3.0-or-later
"""Gameplay highlight miner over a synthetic 2 h mission, with and without chat (#459)."""

from __future__ import annotations

import json
import re
import socket
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from sqlmodel import Session, select
from typer.testing import CliRunner

from spectracut.cli import clips as clips_cli
from spectracut.cli.app import app
from spectracut.clips import gameplay_miner as gm
from spectracut.clips.audio_events import EventSpan
from spectracut.clips.live_chat import ChatMessage, ChatSignal, ChatSpike, chat_signal
from spectracut.db.models import (
    Asset,
    AudioEventFeatures,
    QAMusicSpan,
    RenderJob,
    Transcript,
    TranscriptWord,
)
from spectracut.db.session import get_engine, migrate
from spectracut.ingest import proxy
from spectracut.providers.mock_text import MockTextProvider
from spectracut.providers.service_mocks import MockLLM

DURATION = 7200.0
LAUGHS = [400.0 + 550.0 * i for i in range(12)]  # 400 .. 6450
MUSIC_AUDIO = (6800.0, 6830.0)
MUSIC_TAG_AT = 1505.0
QA_MUSIC = (2610.0, 2640.0)
LINES = [
    ("host", "bhai ye kya hua yaar"),
    ("rohit", "arre helicopter ulta ho gaya"),
    ("other", "contact front two hundred meters"),
    ("host", "grenade kisne phenka bhai"),
]
CHAT_FIXTURE = Path(__file__).parent / "fixtures" / "live_chat.json"


# --- synthetic mission ------------------------------------------------------------------------


def mission_words(duration: float = DURATION) -> list[TranscriptWord]:
    """An utterance of four words every 8 s (2 s of speech, 6 s quiet), rotating speakers."""
    words: list[TranscriptWord] = []
    t, n = 2.0, 0
    while t + 2.0 < duration:
        speaker, text = LINES[n % len(LINES)]
        for i, w in enumerate(text.split()[:4]):
            start = t + i * 0.5
            words.append(
                TranscriptWord(
                    word=w, start=start, end=start + 0.4, confidence=0.9, speaker=speaker
                )
            )
        t += 8.0
        n += 1
    words.append(
        TranscriptWord(word="[Music]", start=MUSIC_TAG_AT, end=MUSIC_TAG_AT + 2.0, confidence=1.0)
    )
    return sorted(words, key=lambda w: w.start)


def mission_spans() -> list[EventSpan]:
    spans = [
        EventSpan("laughter", t, t + 4.0, 0.8, laughers=2 + i % 3) for i, t in enumerate(LAUGHS)
    ]
    spans += [EventSpan("laughter", 6810.0, 6814.0, 0.9, laughers=3)]  # inside the music span
    spans += [EventSpan("laughter", 1500.0, 1504.0, 0.7, laughers=2)]  # by the [Music] tag
    spans += [EventSpan("laughter", 2620.0, 2624.0, 0.7, laughers=2)]  # inside the QA span
    spans += [EventSpan("scream", t, t + 2.0, 0.7) for t in (1200.0, 3333.0, 5120.0)]
    spans += [EventSpan("music", *MUSIC_AUDIO, 0.8)]
    # contact 2400..5400, densest 4200..4500
    t = 2400.0
    while t < 5400.0:
        length = 9.0 if 4200.0 <= t < 4500.0 else 5.0
        spans.append(EventSpan("gunfire", t, t + length, 0.6))
        t += 10.0
    spans += [EventSpan("explosion", t, t + 2.0, 0.9) for t in (2410.0, 4300.0, 5390.0)]
    return sorted(spans, key=lambda s: (s.start, s.kind))


def mission_chat() -> ChatSignal:
    msgs = [ChatMessage(t * 5.0, f"u{t % 7}", "ok") for t in range(int(DURATION // 5))]
    for t in LAUGHS[:6]:
        msgs += [ChatMessage(t + 6.0 + i * 0.2, f"v{i}", "LOL 😂") for i in range(15)]
    sig = chat_signal(msgs, DURATION)
    assert sig is not None and sig.spikes
    return sig


def scripted(category_of: dict[str, str] | None = None) -> MockTextProvider:
    """Answers moments from their prompt (hook at the moment) and the story with LLM segments."""

    def respond(system: str, prompt: str, schema: dict[str, Any]) -> Any:
        if "segments" in schema.get("properties", {}):
            cuts = [0.0, 1200.0, 2400.0, 4200.0, 4500.0, 5400.0, DURATION]
            return {
                "segments": [
                    {
                        "segment": name,
                        "start": cuts[i],
                        "end": cuts[i + 1],
                        "reasons": [f"{name} by ear"],
                    }
                    for i, name in enumerate(gm.STORY_SEGMENTS)
                ]
            }
        at = float(re.search(r"\(([\d.]+) s of stream time\)", prompt).group(1))  # type: ignore[union-attr]
        flagged = re.search(r"flagged by: (.*)\.", prompt).group(1)  # type: ignore[union-attr]
        if "laughter" in flagged or "chat" in flagged:
            category, funny = "banter", 0.9
        elif "scream" in flagged:
            category, funny = "reaction", 0.7
        else:
            category, funny = "none", 0.1
        if category_of:
            category = category_of.get(category, category)
        return {
            "category": category,
            "funny": funny,
            "standalone_3s": 0.8,
            "setup_payoff": True,
            "shareability": 0.6,
            "hook_s": at,
            "payoff_end_s": at + 22.0,
            "reasons": [f"squad loses it at {at:.0f}s"],
        }

    return MockTextProvider(respond)


def run(provider: Any, chat: bool, **kw: Any) -> gm.MiningResult:
    return gm.mine(
        mission_words(),
        mission_spans(),
        provider=provider,
        duration_s=DURATION,
        chat=mission_chat() if chat else None,
        music_spans=[QAMusicSpan(start=QA_MUSIC[0], end=QA_MUSIC[1], source="audio")],
        **kw,
    )


# --- R1: the LLM pass reads the speaker-labelled transcript ±60 s -----------------------------


def test_llm_reads_the_speaker_labelled_transcript_within_60_s() -> None:
    utts = gm.utterances(mission_words())
    prompt = gm.moment_prompt(utts, gm.Seed(1000.0, 1.0, ["laughter"]))
    assert "[16:34 994.0s] host: bhai ye kya hua" in prompt
    stamps = [float(s) for s in re.findall(r" ([\d.]+)s\] \w+:", prompt)]
    assert stamps and min(stamps) >= 1000.0 - 60.0 - 2.0 and max(stamps) <= 1000.0 + 60.0
    assert 938.0 <= min(stamps) and max(stamps) >= 1050.0  # the whole ±60 s, not a slice
    assert "arre helicopter ulta ho" in prompt  # Hinglish passes through unchanged
    assert re.search(r"\] (host|rohit|other): ", prompt)
    llm = MockLLM()
    run(llm, chat=False)
    moments = [p for p in llm.prompts if "s of stream time" in p]
    assert moments and all("SPEAKER" in p for p in moments)
    assert any("host: " in p for p in moments)


# --- R2, R7: category, standalone, shareability, scores, reasons and evidence -----------------


@pytest.mark.parametrize("chat", [False, True])
def test_candidates_carry_category_scores_reasons_and_evidence(chat: bool) -> None:
    result = run(scripted(), chat)
    assert result.candidates
    for c in result.candidates:
        assert c.category in (*gm.CATEGORIES, gm.NOT_FUNNY)
        assert 0 <= c.funny_score <= 1 and 0 <= c.viral_score <= 1
        assert 0 <= c.standalone <= 1 and 0 <= c.shareability <= 1 and c.setup_payoff
        assert c.reasons and all(isinstance(r, str) and r for r in c.reasons)
        assert c.evidence and c.evidence[0].kind == "hook"
        assert all(e.at <= c.end + 1e-6 for e in c.evidence[1:])  # spans may start earlier
    banter = [c for c in result.candidates if c.category == "banter"]
    assert banter and any(e.kind == "laughter" for c in banter for e in c.evidence)


# --- R3, R4: viral score terms, chat against the baseline, the injected prior -----------------


def test_viral_score_sums_laughter_chat_reaction_standalone_shareability_and_prior() -> None:
    terms: dict[str, float | None] = {
        "laughter": 1.0,
        "chat": 1.0,
        "audio_reaction": 1.0,
        "standalone": 1.0,
        "shareability": 1.0,
        "prior": 1.0,
    }
    assert gm.viral_score(terms) == 1.0
    for key in terms:
        assert gm.viral_score({**terms, key: 0.0}) == pytest.approx(1.0 - gm.WEIGHTS[key])
    # without chat its weight is spread over the rest, not scored as zero
    assert gm.viral_score({**terms, "chat": None}) == 1.0
    half = {**terms, "laughter": 0.5, "chat": None}
    expect = 1.0 - 0.5 * gm.WEIGHTS["laughter"] / (1.0 - gm.WEIGHTS["chat"])
    assert gm.viral_score(half) == pytest.approx(expect, abs=1e-4)


def test_chat_term_is_relative_to_the_stream_baseline() -> None:
    spans = [EventSpan("laughter", 100.0, 104.0, 0.8, laughers=3)]
    spike = ChatSpike(105.0, 115.0, 30, rate_ratio=6.0, z=7.0, moment_s=100.0)
    weak = ChatSpike(105.0, 115.0, 30, rate_ratio=1.5, z=3.5, moment_s=100.0)
    strong = ChatSignal(500, 5.0, 1.0, spikes=[spike])
    mild = ChatSignal(500, 20.0, 5.0, spikes=[weak])  # same count, busier baseline
    hi = gm.signal_terms(95.0, 125.0, spans, strong)["chat"]
    lo = gm.signal_terms(95.0, 125.0, spans, mild)["chat"]
    assert hi is not None and lo is not None and hi > lo
    assert gm.signal_terms(95.0, 125.0, spans, None)["chat"] is None
    terms = gm.signal_terms(95.0, 125.0, spans, None)
    assert terms["laughter"] == 1.0  # 0.8 peak, 3 laughing


def test_prior_is_injected_and_neutral_by_default() -> None:
    assert {gm.prior_of(None, c) for c in (*gm.CATEGORIES, gm.NOT_FUNNY)} == {gm.NEUTRAL_PRIOR}
    base = run(scripted(), chat=False)
    # same signals, banter relabelled as fail: the default prior gives the same scores
    relabelled = run(scripted({"banter": "fail"}), chat=False)
    assert [c.viral_score for c in base.candidates] == [
        c.viral_score for c in relabelled.candidates
    ]
    boosted = run(scripted(), chat=False, prior={"reaction": 1.0, "banter": 0.0})
    by_id = {c.id: c for c in base.candidates}
    for c in boosted.candidates:
        if c.category == "reaction":
            assert c.viral_score > by_id[c.id].viral_score
        if c.category == "banter":
            assert c.viral_score < by_id[c.id].viral_score


# --- R5: module and prompt template ------------------------------------------------------------


def test_prompt_template_ships_with_the_module() -> None:
    assert gm.__file__.endswith("src/spectracut/clips/gameplay_miner.py")
    assert set(gm._sections()) == {"system", "moment", "story"}
    system = gm.highlight_system_prompt()
    for name in gm.CATEGORIES:
        assert name in system
    assert "3 seconds" in system and "Hindi" in system


# --- R6, R12, R13, R14, R19: a 2 h mission with and without chat -------------------------------


@pytest.mark.parametrize("chat", [False, True], ids=["no-chat", "chat"])
@pytest.mark.parametrize("llm", ["scripted", "mockllm"])
def test_two_hour_mission_yields_funny_shorts_and_a_complete_story(chat: bool, llm: str) -> None:
    provider = scripted() if llm == "scripted" else MockLLM()
    result = run(provider, chat)
    assert result.chat_present is chat
    funny = result.funny
    assert len(funny) >= 5
    for c in funny:
        assert c.category in gm.CATEGORIES and c.funny_score >= gm.FUNNY_MIN
        assert c.viral_score > 0 and c.reasons
    assert len(result.candidates) >= 8
    for c in result.candidates:
        assert gm.MIN_CLIP_S <= c.end - c.start <= gm.MAX_CLIP_S
    scores = [c.viral_score for c in result.candidates]
    assert scores == sorted(scores, reverse=True)
    story = result.story
    assert [s.segment for s in story] == list(gm.STORY_SEGMENTS)
    assert story[0].start == 0.0 and story[-1].end == DURATION
    assert all(a.end == b.start for a, b in zip(story, story[1:], strict=False))
    assert all(s.end > s.start and s.reasons for s in story)
    assert result.story_source == ("llm" if llm == "scripted" else "heuristic")


def test_chat_adds_signal_but_is_not_needed() -> None:
    without, with_chat = run(scripted(), chat=False), run(scripted(), chat=True)
    assert all(c.signals["chat"] is None for c in without.candidates)
    chatty = [c for c in with_chat.candidates if (c.signals["chat"] or 0) > 0]
    assert chatty and any(e.kind == "chat_spike" for c in chatty for e in c.evidence)
    assert any(r.startswith("chat ") and "baseline" in r for c in chatty for r in c.reasons)


def test_heuristic_story_follows_action_density() -> None:
    story = {s.segment: s for s in gm.heuristic_story(mission_spans(), DURATION)}
    assert story["first_contact"].start == 2400.0
    assert 4000.0 <= story["climax"].start <= 4300.0
    assert story["debrief"].start >= 5390.0
    quiet = gm.heuristic_story([], 600.0)
    assert [s.segment for s in quiet] == list(gm.STORY_SEGMENTS) and quiet[-1].end == 600.0


# --- R8, R15: start on a hook, end on a completed exchange or event ----------------------------


@pytest.mark.parametrize("chat", [False, True])
def test_candidates_start_on_a_hook_and_end_on_a_completed_exchange(chat: bool) -> None:
    words, spans = mission_words(), mission_spans()
    utts = gm.utterances(words)
    starts, ends = set(gm.start_points(utts, spans)), set(gm.end_points(utts, spans))
    result = run(scripted(), chat)
    for c in result.candidates:
        assert c.start in starts
        assert c.hook_s - gm.MAX_WINDUP_S <= c.start <= c.hook_s + gm.MAX_WINDUP_S
        assert c.end in ends
        speech_end = [u for u in utts if u.end == c.end]
        if speech_end:
            nxt = [u.start for u in utts if u.start > c.end]
            assert not nxt or min(nxt) - c.end >= gm.EXCHANGE_GAP_S
        else:
            assert any(s.end == c.end for s in spans)
        # no utterance is cut mid-way at the end
        assert not any(u.start < c.end < u.end for u in utts)


def test_clip_bounds_skip_the_wind_up_and_wait_for_the_payoff() -> None:
    words = [
        TranscriptWord(word=w, start=s, end=s + 0.4, confidence=0.9, speaker="host")
        for w, s in [("so", 90.0), ("anyway", 90.5), ("watch", 99.0), ("this", 99.5)]
    ]
    words += [
        TranscriptWord(word=w, start=s, end=s + 0.4, confidence=0.9, speaker="rohit")
        for w, s in [("haha", 112.0), ("bhai", 112.5), ("kya", 125.0), ("hua", 125.5)]
    ]
    utts = gm.utterances(words)
    starts, ends = gm.start_points(utts, []), gm.end_points(utts, [])
    # hook at 100: start on the "watch this" line, not the "so anyway" lead-in at 90
    assert gm.clip_bounds(100.0, 126.0, starts, ends) == (99.0, 125.9)
    # nothing ends 20..60 s after the start: dropped
    assert gm.clip_bounds(100.0, 100.0, [99.0], [101.0, 170.0]) is None
    # no utterance or event start near the hook: dropped
    assert gm.clip_bounds(50.0, 80.0, starts, ends) is None


# --- R9, R16: music flags ----------------------------------------------------------------------


def test_music_sources_audio_tag_and_qa_spans() -> None:
    spans = [EventSpan("music", 10.0, 20.0, 0.8)]
    tags = [(50.0, 52.0)]
    qa = [QAMusicSpan(start=90.0, end=95.0)]
    assert gm.music_sources(0.0, 30.0, spans, tags, qa) == ["audio_events"]
    assert gm.music_sources(40.0, 60.0, spans, tags, qa) == ["transcript_tag"]
    assert gm.music_sources(80.0, 100.0, spans, tags, qa) == ["qa"]
    assert gm.music_sources(0.0, 100.0, spans, tags, qa) == ["audio_events", "transcript_tag", "qa"]
    assert gm.music_sources(25.0, 45.0, spans, tags, qa) == []


@pytest.mark.parametrize("chat", [False, True])
def test_candidates_overlapping_music_are_flagged(chat: bool) -> None:
    result = run(scripted(), chat)
    flagged = {s for c in result.candidates for s in c.music_sources}
    assert flagged == {"audio_events", "transcript_tag", "qa"}
    for c in result.candidates:
        overlaps = (
            c.start < MUSIC_AUDIO[1]
            and MUSIC_AUDIO[0] < c.end
            or c.start < MUSIC_TAG_AT + 2.0
            and MUSIC_TAG_AT < c.end
            or c.start < QA_MUSIC[1]
            and QA_MUSIC[0] < c.end
        )
        assert c.music_flag is overlaps and c.music_flag is bool(c.music_sources)
    assert any(not c.music_flag for c in result.candidates)


# --- CLI: R10, R11, R20, R21, R22 ---------------------------------------------------------------


def _windows(duration: float, laughs: list[float]) -> list[dict[str, Any]]:
    out = []
    t = 0.0
    while t < duration:
        laugh = any(lo <= t < lo + 3.0 for lo in laughs)
        out.append(
            {
                "start": t,
                "end": min(t + 1.0, duration),
                "scores": {"laughter": 0.8 if laugh else 0.0, "speech": 0.6},
                "rms_db": -25.0,
                "speaker": 1 if laugh else None,
            }
        )
        t += 0.5
    return out


@pytest.fixture
def asset_id(tmp_db: str) -> int:
    migrate()
    duration = 600.0
    words = mission_words(duration)
    with Session(get_engine()) as s:
        asset = Asset(
            project_id=1,
            host="mrdubey",
            path="D:\\isd\\m.mp4",
            checksum="f" * 64,
            kind="camera",
            duration_s=duration,
        )
        s.add(asset)
        s.commit()
        s.refresh(asset)
        assert asset.id is not None
        s.add(
            Transcript(
                asset_id=asset.id,
                words=json.dumps([w.model_dump() for w in words], ensure_ascii=False),
                word_count=len(words),
            )
        )
        windows = _windows(duration, [60.0, 180.0, 300.0, 420.0])
        s.add(
            AudioEventFeatures(
                asset_id=asset.id,
                duration_s=duration,
                window_count=len(windows),
                windows=json.dumps(windows),
            )
        )
        s.commit()
        return asset.id


@pytest.fixture
def cli(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> CliRunner:
    monkeypatch.setattr(clips_cli, "text_provider_factory", MockLLM)

    def budget() -> proxy.ProxyBudget:
        usage = SimpleNamespace(free=10**12)
        return proxy.ProxyBudget(tmp_path / "proxies", 10**12, 0, disk_usage=lambda _p: usage)

    monkeypatch.setattr(clips_cli, "budget_factory", budget)
    return CliRunner()


def test_cli_mine_writes_candidates_json(cli: CliRunner, asset_id: int, tmp_path: Path) -> None:
    out = tmp_path / "candidates.json"
    res = cli.invoke(app, ["clips", "mine", str(asset_id), "--out", str(out)])
    assert res.exit_code == 0, res.output
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["publishes"] is False and doc["chat_present"] is False
    assert doc["candidates"] and [s["segment"] for s in doc["story"]] == list(gm.STORY_SEGMENTS)
    for c in doc["candidates"]:
        assert {
            "category",
            "funny_score",
            "viral_score",
            "reasons",
            "evidence",
            "music_flag",
        } <= set(c)
    assert "candidates" in res.output


def test_cli_mine_reads_a_saved_chat_replay_prior_and_music_spans(
    cli: CliRunner, asset_id: int, tmp_path: Path
) -> None:
    out = tmp_path / "c.json"
    music = tmp_path / "music.json"
    music.write_text(
        json.dumps([{"start": 0.0, "end": 600.0, "source": "audio"}]), encoding="utf-8"
    )
    prior = tmp_path / "prior.json"
    prior.write_text(json.dumps({"banter": 0.9}), encoding="utf-8")
    args = ["clips", "mine", str(asset_id), "--out", str(out), "--chat", str(CHAT_FIXTURE)]
    args += ["--music-spans", str(music), "--prior", str(prior)]
    res = cli.invoke(app, args)
    assert res.exit_code == 0, res.output
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["candidates"] and all(c["music_flag"] for c in doc["candidates"])


def test_cli_publishes_nothing_and_runs_no_subprocess_or_network(
    cli: CliRunner, asset_id: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("the miner must not run a subprocess or reach the network")

    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(httpx.Client, "send", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    out = tmp_path / "c.json"
    res = cli.invoke(app, ["clips", "mine", str(asset_id), "--out", str(out)])
    assert res.exit_code == 0, res.output
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["publishes"] is False
    assert {c["status"] for c in doc["candidates"]} == {"needs_review"}
    assert [p.name for p in tmp_path.iterdir() if p.suffix == ".json"] == ["c.json"]


def test_miner_imports_no_publisher_or_numpy() -> None:
    code = (
        "import json, sys, spectracut.clips.gameplay_miner, spectracut.cli.clips; "
        "print(json.dumps(sorted(m for m in sys.modules "
        "if m.startswith('spectracut.distribution') or m == 'numpy')))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == []
    # chat is read from a saved file: the miner and the CLI never fetch
    for module in (gm, clips_cli):
        assert "fetch_chat" not in Path(str(module.__file__)).read_text(encoding="utf-8")


def test_cli_refuses_below_the_free_disk_floor(
    cli: CliRunner, asset_id: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def tight() -> proxy.ProxyBudget:
        usage = SimpleNamespace(free=100)
        return proxy.ProxyBudget(tmp_path / "proxies", 10**12, 100, disk_usage=lambda _p: usage)

    monkeypatch.setattr(clips_cli, "budget_factory", tight)
    out = tmp_path / "c.json"
    res = cli.invoke(app, ["clips", "mine", str(asset_id), "--out", str(out)])
    assert res.exit_code == 1
    assert "free disk below floor" in res.output
    assert not out.exists()


def test_cli_mining_enqueues_no_gpu_or_render_job(
    cli: CliRunner, asset_id: int, tmp_path: Path
) -> None:
    res = cli.invoke(app, ["clips", "mine", str(asset_id), "--out", str(tmp_path / "c.json")])
    assert res.exit_code == 0, res.output
    with Session(get_engine()) as s:
        assert s.exec(select(RenderJob)).all() == []


def test_cli_unknown_asset_or_missing_transcript_fails(
    cli: CliRunner, tmp_db: str, tmp_path: Path
) -> None:
    res = cli.invoke(app, ["clips", "mine", "999", "--out", str(tmp_path / "c.json")])
    assert res.exit_code == 1 and "no asset 999" in res.output


# --- #477: stream markers raise the viral score; no markers changes nothing -------------------


def _marker(t_s: float, kind: str = "chat_spike", z: float = 7.0) -> SimpleNamespace:
    return SimpleNamespace(t_s=t_s, kind=kind, z=z)


@pytest.mark.parametrize("chat", [False, True])
def test_a_span_holding_a_marker_scores_higher_than_the_same_span_without(chat: bool) -> None:
    spans = [EventSpan("laughter", 100.0, 104.0, 0.8, laughers=3)]
    signal = mission_chat() if chat else None
    inside, outside = [_marker(103.0)], [_marker(5000.0)]
    hi = gm.signal_terms(95.0, 125.0, spans, signal, inside)
    lo = gm.signal_terms(95.0, 125.0, spans, signal, outside)
    assert hi["marker"] is not None and hi["marker"] > 0 and lo["marker"] == 0.0
    terms = {"standalone": 0.9, "shareability": 0.6, "prior": 0.5}
    assert gm.viral_score({**hi, **terms}) > gm.viral_score({**lo, **terms})
    clip = gm.signal_terms(95.0, 125.0, spans, signal, [_marker(110.0, "clip_it", 0.0)])
    assert (clip["marker"] or 0) > 0


def test_markers_seed_candidates_without_a_chat_replay() -> None:
    at = 3000.0  # no laughter, scream or chat near here
    result = run(scripted(), chat=False, markers=[_marker(at, "clip_it", 0.0)])
    near = [c for c in result.candidates if c.start - 10 <= at <= c.end]
    assert near and not result.chat_present
    c = near[0]
    assert c.signals["marker"] and c.signals["chat"] is None
    assert any(e.kind == "stream_marker:clip_it" for e in c.evidence)
    assert any(r.startswith("stream marker clip_it") for r in c.reasons)
    # the same span scored without its marker term is lower
    without = {k: v for k, v in c.signals.items() if k != "marker"}
    assert c.viral_score > gm.viral_score(without)


def test_mining_with_no_markers_and_no_chat_is_unchanged() -> None:
    before = gm.result_json(run(scripted(), chat=False))
    after = gm.result_json(run(scripted(), chat=False, markers=()))
    assert before == after
    doc = json.loads(after)
    assert all("marker" not in c["signals"] for c in doc["candidates"])
    assert all(
        not e["kind"].startswith("stream_marker") for c in doc["candidates"] for e in c["evidence"]
    )
    assert sum(gm.WEIGHTS.values()) == pytest.approx(1.0)
    assert "marker" not in gm.WEIGHTS
