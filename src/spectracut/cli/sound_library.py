# SPDX-License-Identifier: AGPL-3.0-or-later
"""``spectracut sound library``: verify a licensed SFX library and add sounds to it."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

library_app = typer.Typer(no_args_is_help=True, help="Licensed SFX library (manifest + WAVs).")


@library_app.command("verify")
def verify_cmd(
    root: Annotated[Path, typer.Argument(help="Library directory holding manifest.json.")],
) -> None:
    """Check every manifest entry: file present, sha256 matching, readable WAV."""
    from spectracut.audio.library import load_manifest, verify

    try:
        manifest = load_manifest(root)
    except (OSError, ValueError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc
    problems = verify(manifest, root)
    for p in problems:
        typer.echo(p, err=True)
    if problems:
        raise typer.Exit(1)
    typer.echo(f"ok: {len(manifest.entries)} sounds")


@library_app.command("add")
def add_cmd(
    file: Annotated[Path, typer.Argument(help="Sound file (WAV, or any format with ffmpeg).")],
    root: Annotated[Path, typer.Option("--root", help="Library directory.")],
    sound_id: Annotated[str, typer.Option("--id", help="Slug id.")],
    family: Annotated[str, typer.Option(help="impact, whoosh, ui, latch, card, glitch, riser...")],
    source: Annotated[str, typer.Option(help="mixkit, freesound, generated...")],
    licence: Annotated[str, typer.Option(help="Allowlisted licence id, e.g. CC0-1.0.")],
    url: Annotated[str, typer.Option(help="Page URL of the sound.")] = "",
    download_url: Annotated[str, typer.Option()] = "",
    title: Annotated[str, typer.Option()] = "",
    author: Annotated[str, typer.Option()] = "",
    attribution: Annotated[str | None, typer.Option(help="Required for CC-BY.")] = None,
    licence_url: Annotated[str, typer.Option()] = "",
    tags: Annotated[str, typer.Option(help="Comma-separated tags.")] = "",
    notes: Annotated[str, typer.Option()] = "",
) -> None:
    """Import FILE into the library and record it in the manifest."""
    from spectracut.audio.library import (
        LibraryImportError,
        LibraryManifest,
        import_file,
        load_manifest,
        save_manifest,
    )

    try:
        manifest = load_manifest(root) if (root / "manifest.json").is_file() else LibraryManifest()
        if any(e.id == sound_id for e in manifest.entries):
            raise LibraryImportError(f"id {sound_id!r} is already in the manifest")
        meta: dict[str, object] = {
            "id": sound_id,
            "family": family,
            "source": source,
            "licence": licence,
            "title": title or sound_id,
            "page_url": url,
            "download_url": download_url,
            "author": author,
            "attribution": attribution,
            "tags": tuple(t.strip() for t in tags.split(",") if t.strip()),
            "notes": notes,
        }
        if licence_url:
            meta["licence_url"] = licence_url
        entry = import_file(file, root, meta)
        save_manifest(manifest.with_entry(entry), root)
    except (LibraryImportError, OSError, ValueError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"added {entry.id} ({entry.family}, {entry.duration_s:.2f} s, {entry.licence})")
