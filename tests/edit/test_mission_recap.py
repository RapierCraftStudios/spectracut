# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mission recap: a 2 h mission becomes an 8–15 min story-ordered OTIO cut (#413)."""

from __future__ import annotations

import json
from fractions import Fraction

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from spectracut.captions.build import to_ass, to_srt
from spectracut.captions.style import style_for
from spectracut.db.models import Asset, RenderJob, TranscriptWord, YoutubeVod
from spectracut.db.session import get_engine
from spectracut.distribution.chapters import chapters, format_chapters
from spectracut.distribution.youtube import compose_description
from spectracut.edit import (
    Clip,
    Edit,
    MediaSignals,
    RecapError,
    Segment,
    SegmentMap,
    Transition,
    build_recap_edit,
    from_otio,
    plan_recap,
    request_sections,
    to_otio,
)
from spectracut.edit.mission_recap import (
    MAX_WINDOW_S,
    STORY,
    RecapPlan,
    Window,
    fetch_windows,
    recap_titles,
    section_media,
    section_words,
    speaker_cues,
)
from spectracut.ingest import youtube_source as yt

MISSION_S = 7200.0
BOUNDS = [
    ("briefing", 0, 900),
    ("insertion", 900, 1800),
    ("first-contact", 1800, 3000),
    ("escalation", 3000, 4500),
    ("climax", 4500, 6000),
    ("exfil", 6000, 6900),
    ("debrief", 6900, 7200),
]
ISD = "UClvM3i497qdOzkgBDad04nQ"


def segment_map() -> SegmentMap:
    return SegmentMap(tuple(Segment(kind, float(a), float(b)) for kind, a, b in BOUNDS))


def mission() -> tuple[list[TranscriptWord], MediaSignals]:
    """Comms bursts of 20 words every 60 s; between them menus, loading, walking or silence.

    Word gaps vary so cut points must avoid words that do not sit on frames."""
    words: list[TranscriptWord] = []
    n = int(MISSION_S)
    loud, diff, luma = [-20.0] * n, [0.05] * n, [0.5] * n
    for b, t0 in enumerate(range(20, n - 30, 60)):
        for i in range(20):
            start = t0 + i * 0.61 + (0.013 * (i % 3))
            speaker = "Host" if (i // 4 + b) % 2 == 0 else "other"
            words.append(
                TranscriptWord(
                    word=f"w{b}x{i}",
                    start=start,
                    end=start + 0.47,
                    confidence=0.9,
                    speaker=speaker,
                )
            )
        quiet_from, quiet_to = t0 + 16, t0 + 56
        for s in range(quiet_from, min(quiet_to, n)):
            kind = b % 4
            if kind == 0:
                diff[s] = 0.0
            elif kind == 1:
                diff[s], luma[s] = 0.0, 0.02
            elif kind == 2:
                loud[s] = -70.0
    return words, MediaSignals(loud, diff, luma)


def media_for(windows: list[Window]) -> dict[Window, str]:
    return {w: f"/vods/sec-{w[0]:g}-{w[1]:g}.mp4" for w in windows}


def recap() -> tuple[RecapPlan, Edit, dict[Window, str], list[TranscriptWord]]:
    words, sig = mission()
    plan = plan_recap(segment_map(), words, MISSION_S, sig)
    media = media_for(fetch_windows(plan, MISSION_S))
    return plan, build_recap_edit(plan, media, name="Op Iron recap"), media, words


def test_two_hour_mission_makes_an_8_to_15_min_otio_with_segments_in_order() -> None:
    plan, edit, _, _ = recap()
    back = from_otio(to_otio(edit))
    assert 480 <= float(back.seconds) <= 900
    kinds = [m.name.split(":")[0] for m in sorted(back.markers, key=lambda m: m.frame)]
    assert kinds == [k for k, _, _ in BOUNDS]
    assert tuple(kinds[: len(STORY)]) == STORY
    starts = [float(s.start) for s in plan.spans]
    assert starts == sorted(starts)


def test_dead_time_is_cut_and_comms_are_kept() -> None:
    plan, _, _, words = recap()
    assert {d.reason for d in plan.dead} == {"menu", "loading", "silence", "walking"}
    for span in plan.spans:
        for d in plan.dead:
            assert span.end <= Fraction(d.start) or span.start >= Fraction(d.end)
        inside = [w for w in words if span.start <= w.start and w.end <= span.end]
        assert len(inside) >= 5


def _vod_time(clip: Clip, edge: int, fps: Fraction) -> Fraction:
    start = float(clip.media_ref.rsplit("sec-", 1)[1].split("-")[0])
    return Fraction(start) + Fraction(edge) / fps


def test_no_cut_lands_mid_word() -> None:
    _, edit, _, words = recap()
    fps = edit.rate.fps
    clips = edit.tracks[0].clips()
    assert clips
    for clip in clips:
        assert clip.source_out is not None
        for t in (_vod_time(clip, clip.source_in, fps), _vod_time(clip, clip.source_out, fps)):
            for w in words:
                assert not Fraction(w.start) < t < Fraction(w.end), (clip.id, float(t), w)


def test_transitions_are_under_one_second() -> None:
    _, edit, _, _ = recap()
    transitions = [i for t in edit.tracks for i in t.items if isinstance(i, Transition)]
    assert len(transitions) == len(BOUNDS) - 1
    one_second = edit.rate.frames(1)
    for tr in transitions:
        assert 0 < tr.in_offset + tr.out_offset < one_second


def test_chapters_come_from_the_segment_map_and_go_into_the_description() -> None:
    _, edit, _, _ = recap()
    titles = recap_titles(segment_map())
    found = chapters(from_otio(to_otio(edit)), titles)
    assert [c.title for c in found] == [
        "Briefing",
        "Insertion",
        "First Contact",
        "Escalation",
        "Climax",
        "Exfil",
        "Debrief",
    ]
    assert found[0].start_s == 0
    description = compose_description("Operation Iron.", format_chapters(found), None, [])
    assert "Chapters\n0:00 Briefing\n" in description
    assert "First Contact" in description


def test_custom_segment_title_becomes_the_chapter_title() -> None:
    sm = SegmentMap(
        tuple(
            Segment(k, float(a), float(b), "Hot LZ" if k == "insertion" else "")
            for k, a, b in BOUNDS
        )
    )
    assert recap_titles(sm)["insertion"] == "Hot LZ"


def test_speaker_labelled_captions() -> None:
    _, edit, media, words = recap()
    style = style_for("16:9")
    items = speaker_cues(edit, section_words(words, media), style, {"other": "Squad"})
    assert items
    firsts = {c.lines[0].split(":")[0] for c in items}
    assert firsts == {"Host", "Squad"}
    for c in items:
        assert c.lines[0].split(":")[0] in {"Host", "Squad"}
        assert sum(c.line_sizes) == len(c.words)
    for a, b in zip(items, items[1:], strict=False):
        assert a.end <= b.start
    assert "Host: " in to_srt(items)
    assert "Squad:" in to_ass(items, style)


def test_segment_map_needs_every_beat_in_order() -> None:
    swapped = [BOUNDS[1], BOUNDS[0], *BOUNDS[2:]]
    for bad in (BOUNDS[:-2], swapped, [*BOUNDS[:-1], ("debrief", 6800, 7200)]):
        with pytest.raises(RecapError):
            SegmentMap(tuple(Segment(k, float(a), float(b)) for k, a, b in bad))
    SegmentMap(tuple(Segment(k, float(a), float(b)) for k, a, b in BOUNDS[:-1]))


def test_too_little_comms_is_an_error_not_a_short_recap() -> None:
    words, sig = mission()
    sparse = [w for w in words if int(w.word.split("x")[1]) < 4]
    with pytest.raises(RecapError):
        plan_recap(segment_map(), sparse, MISSION_S, sig)


def test_fetch_windows_cover_every_span_and_respect_the_section_limit() -> None:
    plan, _, _, _ = recap()
    windows = fetch_windows(plan, MISSION_S)
    assert all(0 < b - a <= MAX_WINDOW_S for a, b in windows)
    fetched = sum(b - a for a, b in windows)
    assert fetched < plan.seconds + 2 * len(windows) + 1
    assert fetched < 0.15 * MISSION_S


@pytest.fixture
def allow(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(yt.CHANNELS_ENV, ISD)
    monkeypatch.setenv(yt.VOD_DIR_ENV, "D:/vods")


def test_only_the_needed_sections_are_queued_as_worker_jobs(
    client: TestClient, allow: None
) -> None:
    plan, _, _, _ = recap()
    with Session(get_engine()) as s:
        vod = YoutubeVod(vod_id="vod00000001", channel_id=ISD, duration_s=MISSION_S)
        s.add(vod)
        s.commit()
        s.refresh(vod)
        windows = fetch_windows(plan, vod.duration_s)
        with pytest.raises(RecapError):
            section_media(s, vod, plan)
        first = windows[0]
        s.add(
            Asset(
                project_id=1,
                path="D:/vods/first.mp4",
                checksum=yt.asset_checksum(vod.vod_id, "section", *first),
                kind="broll",
                source="youtube",
                vod_id=vod.vod_id,
                span_start_s=first[0],
                span_end_s=first[1],
            )
        )
        s.commit()
        jobs = request_sections(s, vod, plan)
        assert len(jobs) == len(windows) - 1
        payloads = [json.loads(j.payload) for j in s.exec(select(RenderJob)).all()]
    assert sorted((p["start_s"], p["end_s"]) for p in payloads) == windows[1:]
    assert {p["mode"] for p in payloads} == {"section"}
    assert all(p["upload"].endswith("/fetch-report") for p in payloads)


def test_section_media_maps_windows_to_fetched_paths(client: TestClient, allow: None) -> None:
    plan, _, _, _ = recap()
    with Session(get_engine()) as s:
        vod = YoutubeVod(vod_id="vod00000002", channel_id=ISD, duration_s=MISSION_S)
        s.add(vod)
        s.commit()
        s.refresh(vod)
        windows = fetch_windows(plan, vod.duration_s)
        for a, b in windows:
            s.add(
                Asset(
                    project_id=1,
                    path=f"D:/vods/{a:g}.mp4",
                    checksum=yt.asset_checksum(vod.vod_id, "section", a, b),
                    kind="broll",
                    source="youtube",
                    vod_id=vod.vod_id,
                )
            )
        s.commit()
        media = section_media(s, vod, plan)
        assert request_sections(s, vod, plan) == []
    edit = build_recap_edit(plan, media)
    assert {c.media_ref for c in edit.tracks[0].clips()} <= set(media.values())
