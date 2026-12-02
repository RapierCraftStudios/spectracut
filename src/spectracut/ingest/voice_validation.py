# SPDX-License-Identifier: AGPL-3.0-or-later
"""Blind validation of a frozen voice profile: 60 stratified clips, population-weighted P and R.

Lines (runs of scored words) are put in similarity strata. A check draws 60 lines across the
strata, proportional to their size with a floor per stratum so the rare high and low ends are
heard too. The owner answers host / other / unsure without seeing any score. Each answered line
stands for population / answered lines of its stratum, so precision and recall estimate the whole
population, not the sample. The suggested cut-off is the one with the best recall at precision
>= 0.85; the owner accepts it (recorded by name) and every transcript is relabelled.

    python -m spectracut.ingest.voice_validation report [--profile NAME]

prints ``cutoff=0.32 precision=0.89 recall=0.82`` for the stored, validated cut-off (exit 1 when
there is no frozen profile or its cut-off was never validated).
"""

from __future__ import annotations

import argparse
import random
import sys
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlmodel import Session, col, select

from spectracut.db.models import (
    Asset,
    Transcript,
    VoiceCheckClip,
    VoiceCheckClipRead,
    VoiceClipUpload,
    VoiceCutoffPoint,
    VoiceProfile,
    VoiceReport,
)
from spectracut.ingest import proxy, voice

CHECK_SIZE = 60
MIN_PER_STRATUM = 4
TARGET_PRECISION = 0.85
LINE_GAP_S = 0.6
LINE_MAX_S = 8.0
# Similarity strata edges; the last stratum holds the quote-grade lines (>= 0.55).
STRATA = (-1.0, 0.0, 0.15, 0.25, 0.32, 0.4, 0.55, 1.0001)
ANSWERS = ("host", "other", "unsure")


@dataclass(frozen=True)
class Line:
    asset_id: int
    start: float
    end: float
    similarity: float


@dataclass(frozen=True)
class Answered:
    similarity: float
    stratum: int
    population: int
    host: bool


def stratum_of(similarity: float) -> int:
    for i in range(len(STRATA) - 1):
        if similarity < STRATA[i + 1]:
            return i
    return len(STRATA) - 2


def lines_of(asset_id: int, row: Transcript) -> list[Line]:
    """Runs of scored words (gap < 0.6 s, at most 8 s) with their mean similarity."""
    out: list[Line] = []
    run: list[tuple[float, float, float]] = []

    def close() -> None:
        if run:
            sims = [s for _, _, s in run]
            out.append(Line(asset_id, run[0][0], run[-1][1], round(sum(sims) / len(sims), 4)))
            run.clear()

    for w in voice.words_of(row):
        if w.similarity is None:
            close()
            continue
        if run and (w.start - run[-1][1] >= LINE_GAP_S or w.end - run[0][0] > LINE_MAX_S):
            close()
        run.append((w.start, w.end, w.similarity))
    close()
    return out


def population(session: Session) -> list[Line]:
    lines: list[Line] = []
    for asset in session.exec(select(Asset).where(col(Asset.transcript_id).is_not(None))).all():
        row = session.get(Transcript, asset.transcript_id)
        if row is not None and asset.id is not None:
            lines.extend(lines_of(asset.id, row))
    return lines


def allocate(
    sizes: dict[int, int], n: int = CHECK_SIZE, floor: int = MIN_PER_STRATUM
) -> dict[int, int]:
    """Clips per stratum: a floor each, the rest by size, never above a stratum's size."""
    alloc = {s: min(size, floor) for s, size in sizes.items() if size}
    left = n - sum(alloc.values())
    while left > 0:
        room = {s: sizes[s] - alloc[s] for s in alloc if sizes[s] > alloc[s]}
        if not room:
            break
        total = sum(room.values())
        given = 0
        for s in sorted(room, key=lambda k: -room[k]):
            share = min(room[s], max(1, round(left * room[s] / total)), left - given)
            alloc[s] += share
            given += share
            if given >= left:
                break
        left -= given
    return alloc


def sample(
    lines: Sequence[Line], n: int = CHECK_SIZE, seed: int = 410
) -> list[tuple[Line, int, int]]:
    """(line, stratum, stratum population) for a stratified random sample of n lines."""
    by: dict[int, list[Line]] = defaultdict(list)
    for line in lines:
        by[stratum_of(line.similarity)].append(line)
    rng = random.Random(seed)
    out: list[tuple[Line, int, int]] = []
    for s, k in sorted(allocate({s: len(v) for s, v in by.items()}, n).items()):
        for line in rng.sample(by[s], k):
            out.append((line, s, len(by[s])))
    rng.shuffle(out)  # blind: the order says nothing about the score
    return out


def weighted_pr(answers: Sequence[Answered], cutoff: float) -> tuple[float | None, float | None]:
    """Population-weighted precision and recall of `similarity >= cutoff` as the host."""
    answered: dict[int, int] = defaultdict(int)
    for a in answers:
        answered[a.stratum] += 1
    tp = fp = fn = 0.0
    for a in answers:
        w = a.population / answered[a.stratum]
        predicted = a.similarity >= cutoff
        if predicted and a.host:
            tp += w
        elif predicted:
            fp += w
        elif a.host:
            fn += w
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    return precision, recall


def point(answers: Sequence[Answered], cutoff: float) -> VoiceCutoffPoint:
    p, r = weighted_pr(answers, cutoff)
    f1 = 2 * p * r / (p + r) if p is not None and r is not None and p + r else None
    return VoiceCutoffPoint(
        cutoff=round(cutoff, 4), precision=_round(p), recall=_round(r), f1=_round(f1)
    )


def _round(x: float | None) -> float | None:
    return None if x is None else round(x, 4)


def candidates(answers: Sequence[Answered]) -> list[float]:
    grid = {round(-0.2 + 0.05 * i, 2) for i in range(21)}
    grid.update(round(a.similarity, 4) for a in answers)
    return sorted(grid)


def suggest(
    points: Sequence[VoiceCutoffPoint], target: float = TARGET_PRECISION
) -> VoiceCutoffPoint | None:
    """Best recall at precision >= target (ties: higher precision); else the best F1."""
    ok = [
        p
        for p in points
        if p.precision is not None and p.recall is not None and p.precision >= target
    ]
    if ok:
        return max(ok, key=lambda p: (p.recall or 0.0, p.precision or 0.0, -p.cutoff))
    scored = [p for p in points if p.f1 is not None]
    return max(scored, key=lambda p: (p.f1 or 0.0, -p.cutoff)) if scored else None


def answered_of(clips: Sequence[VoiceCheckClip]) -> list[Answered]:
    return [
        Answered(c.similarity, c.stratum, c.population, c.answer == "host")
        for c in clips
        if c.answer in ("host", "other")
    ]


# --- storage and API views ---------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(UTC)


def clips_of(session: Session, profile: VoiceProfile) -> list[VoiceCheckClip]:
    return list(
        session.exec(
            select(VoiceCheckClip)
            .where(VoiceCheckClip.profile_id == profile.id)
            .order_by(col(VoiceCheckClip.id))
        ).all()
    )


def clip_to_read(clip: VoiceCheckClip) -> VoiceCheckClipRead:
    assert clip.id is not None
    return VoiceCheckClipRead(
        id=clip.id,
        asset_id=clip.asset_id,
        start=clip.start,
        end=clip.end,
        has_audio=bool(clip.audio_path),
        answer=clip.answer,
    )


def clips_upload_path(profile_id: int) -> str:
    return f"/api/voices/uploads/check/{profile_id}"


def create_check(
    session: Session, profile: VoiceProfile, n: int = CHECK_SIZE, seed: int = 410
) -> list[VoiceCheckClip]:
    """Draw a new blind check for a frozen profile and queue the clip audio on the workers."""
    if profile.status != "frozen" or profile.id is None:
        raise voice.VoiceError("validate a frozen profile")
    drawn = sample(population(session), n, seed)
    if not drawn:
        raise voice.VoiceError("no scored transcript words yet")
    for old in clips_of(session, profile):
        session.delete(old)
    rows = []
    for line, stratum, pop in drawn:
        row = VoiceCheckClip(
            profile_id=profile.id,
            asset_id=line.asset_id,
            start=line.start,
            end=line.end,
            similarity=line.similarity,
            stratum=stratum,
            population=pop,
        )
        session.add(row)
        rows.append(row)
    session.commit()
    by_asset: dict[int, list[dict[str, float | int]]] = defaultdict(list)
    for row in rows:
        session.refresh(row)
        by_asset[row.asset_id].append({"id": row.id or 0, "start": row.start, "end": row.end})
    for asset_id, spans in sorted(by_asset.items()):
        asset = session.get(Asset, asset_id)
        if asset is not None:
            voice.enqueue_embed(
                session, asset, "clips", clips_upload_path(profile.id), {"clips": spans}, profile.id
            )
    return rows


def store_clip_audio(
    session: Session,
    profile: VoiceProfile,
    upload: VoiceClipUpload,
    budget: proxy.ProxyBudget | None = None,
) -> int:
    stored = 0
    for item in upload.clips:
        clip = session.get(VoiceCheckClip, item.id)
        if clip is None or clip.profile_id != profile.id:
            continue
        clip.audio_path = voice.write_audio(f"check-{profile.id}-{clip.id}.ogg", item.audio, budget)
        session.add(clip)
        stored += 1
    session.commit()
    return stored


def record_answer(session: Session, clip: VoiceCheckClip, answer: str) -> VoiceCheckClip:
    if answer not in ANSWERS:
        raise voice.VoiceError(f"answer must be one of {ANSWERS}")
    clip.answer = answer
    clip.answered_at = _now()
    session.add(clip)
    session.commit()
    session.refresh(clip)
    return clip


def report(session: Session, profile: VoiceProfile) -> VoiceReport:
    clips = clips_of(session, profile)
    answers = answered_of(clips)
    points = [point(answers, c) for c in candidates(answers)] if answers else []
    pops = {c.stratum: c.population for c in clips}
    assert profile.id is not None
    return VoiceReport(
        profile_id=profile.id,
        clips=len(clips),
        answered=sum(1 for c in clips if c.answer is not None),
        population=sum(pops.values()),
        points=points,
        suggested=suggest(points),
        stored_cutoff=profile.cutoff,
        cutoff_validated=profile.cutoff_validated,
    )


def accept_cutoff(
    session: Session, profile: VoiceProfile, cutoff: float, accepted_by: str
) -> VoiceProfile:
    """Store the owner's accepted cut-off with its measured P and R, then relabel every word."""
    if profile.status != "frozen":
        raise voice.VoiceError("accept a cut-off on a frozen profile")
    answers = answered_of(clips_of(session, profile))
    if not answers:
        raise voice.VoiceError("answer the blind clips first")
    p, r = weighted_pr(answers, cutoff)
    profile.cutoff = cutoff
    profile.cutoff_validated = True
    profile.cutoff_accepted_by = accepted_by.strip()
    profile.precision = None if p is None else round(p, 4)
    profile.recall = None if r is None else round(r, 4)
    session.add(profile)
    session.commit()
    session.refresh(profile)
    voice.relabel_all(session, profile)
    return profile


def report_line(profile: VoiceProfile) -> str:
    p = "n/a" if profile.precision is None else f"{profile.precision:.2f}"
    r = "n/a" if profile.recall is None else f"{profile.recall:.2f}"
    return f"profile={profile.name} cutoff={profile.cutoff:.2f} precision={p} recall={r}"


def main(argv: Sequence[str] | None = None, session: Session | None = None) -> int:
    parser = argparse.ArgumentParser(prog="voice_validation", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    rep = sub.add_parser("report", help="the stored cut-off and its validated precision and recall")
    rep.add_argument("--profile", default=None, help="profile name (default: the latest frozen)")
    args = parser.parse_args(argv)
    if session is None:
        from spectracut.db.session import get_engine

        with Session(get_engine()) as own:
            return _report(own, args.profile)
    return _report(session, args.profile)


def _report(session: Session, name: str | None) -> int:
    query = select(VoiceProfile).where(VoiceProfile.status == "frozen")
    if name:
        query = query.where(VoiceProfile.name == name)
    profile = session.exec(query.order_by(col(VoiceProfile.frozen_at).desc())).first()
    if profile is None:
        print("no frozen voice profile", file=sys.stderr)
        return 1
    print(report_line(profile))
    if not profile.cutoff_validated:
        print("cut-off not validated: run the blind check on /voice-check", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
