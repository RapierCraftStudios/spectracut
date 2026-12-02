# SPDX-License-Identifier: AGPL-3.0-or-later
"""``spectracut clips``: mine gameplay highlight candidates into a JSON file (#459).

    spectracut clips mine 42 --out candidates.json --chat abc123DEF45.live_chat.json

Reads the asset's transcript and audio-event features from the local database, plus an optional
saved chat replay (yt-dlp live_chat.json; no fetch), #416 music spans and a category prior. Writes
one JSON file behind the free-disk floor. It publishes, posts and uploads nothing, and enqueues no
job: every candidate is ``needs_review``.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import typer
from sqlmodel import Session, col, select

from spectracut.clips import gameplay_miner as gm
from spectracut.clips.audio_events import all_spans, windows_of
from spectracut.clips.live_chat import chat_signal, parse_chat
from spectracut.db.models import Asset, AudioEventFeatures, QAMusicSpan, Transcript, TranscriptWord
from spectracut.db.session import get_engine, migrate
from spectracut.ingest import proxy
from spectracut.ingest.transcript import check_free_floor
from spectracut.providers.base import TextProvider
from spectracut.providers.registry import Service, get_provider

clips_app = typer.Typer(
    help="Gameplay clip mining: highlight candidates as JSON (publishes nothing)."
)


def _default_provider() -> TextProvider:
    provider: TextProvider = get_provider(Service.llm)
    return provider


# Tests and callers may swap these.
text_provider_factory: Callable[[], TextProvider] = _default_provider
budget_factory: Callable[[], proxy.ProxyBudget] = proxy.ProxyBudget.from_env


def _fail(message: str) -> typer.Exit:
    typer.echo(message, err=True)
    return typer.Exit(1)


@clips_app.command("mine")
def mine_cmd(
    asset_id: Annotated[int, typer.Argument(help="Asset id with a transcript (and audio events).")],
    out: Annotated[Path, typer.Option("--out", help="Where to write the candidates JSON.")],
    chat: Annotated[
        Path | None, typer.Option("--chat", help="Saved yt-dlp live_chat.json.")
    ] = None,
    music_spans: Annotated[
        Path | None,
        typer.Option("--music-spans", help="JSON list of #416 music spans {start, end, source}."),
    ] = None,
    prior: Annotated[
        Path | None,
        typer.Option("--prior", help="JSON map category -> weight 0..1 (learned prior, #418)."),
    ] = None,
) -> None:
    """Score Shorts candidates and the mission story map; write them as JSON for review."""
    migrate()
    with Session(get_engine()) as session:
        asset = session.get(Asset, asset_id)
        if asset is None:
            raise _fail(f"no asset {asset_id}")
        transcript = session.exec(
            select(Transcript)
            .where(Transcript.asset_id == asset_id)
            .order_by(col(Transcript.id).desc())
        ).first()
        if transcript is None:
            raise _fail(f"asset {asset_id} has no transcript yet")
        features = session.exec(
            select(AudioEventFeatures).where(AudioEventFeatures.asset_id == asset_id)
        ).first()
        words = [TranscriptWord.model_validate(w) for w in json.loads(transcript.words)]
        spans = all_spans(windows_of(features)) if features is not None else []
        duration = asset.duration_s or (features.duration_s if features else 0.0) or None
    signal = None
    if chat is not None:
        with chat.open(encoding="utf-8", errors="replace") as fh:
            signal = chat_signal(parse_chat(fh), duration)
    music = (
        [QAMusicSpan.model_validate(m) for m in json.loads(music_spans.read_text("utf-8"))]
        if music_spans is not None
        else []
    )
    weights = (
        {str(k): float(v) for k, v in json.loads(prior.read_text("utf-8")).items()}
        if prior is not None
        else None
    )
    result = gm.mine(
        words,
        spans,
        provider=text_provider_factory(),
        duration_s=duration,
        chat=signal,
        music_spans=music,
        prior=weights,
    )
    payload = gm.result_json(result).encode("utf-8")
    try:
        check_free_floor(len(payload), budget_factory())
    except proxy.DiskBudgetExceeded as e:
        raise _fail(f"not written: {e}") from None
    out.write_bytes(payload)
    typer.echo(
        f"{len(result.candidates)} candidates ({len(result.funny)} funny), "
        f"{len(result.story)} story segments ({result.story_source}), "
        f"chat {'yes' if result.chat_present else 'no'} -> {out}"
    )
