# SPDX-License-Identifier: AGPL-3.0-or-later
"""``spectracut sound pass``: picture events + music in; stems, master, cue plan and notes out."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any, Literal

import typer

from spectracut.cli.sound_library import library_app

sound_app = typer.Typer(no_args_is_help=True, help="Sound design and edit rhythm.")
sound_app.add_typer(library_app, name="library")


def run_pass(
    events_path: Path,
    out: Path,
    *,
    music_path: Path | None = None,
    music_offset_s: float = 0.0,
    style_name: str = "auto",
    brief: str = "",
    cut_index: int = -1,
    title: str = "Sound engine: edit-rhythm suggestions",
    music_shareable: bool = True,
    frames_from: str = "picture",
) -> dict[str, Any]:
    """Run the whole pass and write its files into ``out``; returns the report."""
    from spectracut.audio.beat_lock import offbeat_runs
    from spectracut.audio.design import (
        design,
        frame_mismatches,
        moments_from_edit_events,
        music_features,
        to_recipe,
    )
    from spectracut.audio.mixdown import fit_length, master, mix_pass, render_stems
    from spectracut.audio.procedural import ProceduralGenerator
    from spectracut.audio.render import read_wav, write_wav
    from spectracut.audio.style import classify_style, get_style
    from spectracut.edit.rhythm import (
        PictureEvent,
        Suggestion,
        bar_energy_db,
        check_rhythm,
        music_map_from_edit_events,
        plan_rhythm,
        render_notes,
    )
    from spectracut.edit.timeline import FrameRate
    from spectracut.qa.hit_variety import check_hit_variety, diversify_hits
    from spectracut.qa.sound_design import (
        check_hierarchy,
        check_repetition,
        check_sync,
        check_vacuums,
    )

    doc = json.loads(events_path.read_text())
    if frames_from not in ("picture", "field"):
        raise typer.BadParameter("--frames must be picture or field")
    policy: Literal["picture", "field"] = "picture" if frames_from == "picture" else "field"
    moments, fps, frames, unknown = moments_from_edit_events(doc, cut_index, frames=policy)
    mismatched = frame_mismatches(doc, cut_index)
    rate = FrameRate.of(fps)
    duration_s = float(rate.seconds(frames))
    sr = 48000
    music = None
    if music_path is not None:
        msr, raw = read_wav(music_path)
        if msr != sr:
            raise typer.BadParameter(f"{music_path}: {msr} Hz; convert to {sr} Hz first")
        n = round(duration_s * sr)
        music = fit_length(raw, n, round(music_offset_s * sr))
    probe = music_map_from_edit_events(doc, duration_s)
    energy = None
    if music is not None:
        edges_ok = [d for d in probe.downbeats if d > 0]
        energy = bar_energy_db(music, sr, edges_ok)
    mmap = music_map_from_edit_events(doc, duration_s, bar_energy=energy)

    ranking = []
    if style_name == "auto":
        feats = music_features(music, sr, mmap.tempo_bpm) if music is not None else None
        ranking = classify_style(brief, feats)
        style = get_style(ranking[0].name)
    else:
        style = get_style(style_name)
    plan = design(
        moments,
        style,
        rate=rate,
        duration_frames=frames,
        music=mmap,
        sample_rate=sr,
        salt=events_path.stem,
    )
    plan, variety_changes = diversify_hits(plan, ProceduralGenerator())
    out.mkdir(parents=True, exist_ok=True)
    (out / "cueplan.json").write_text(plan.model_dump_json(indent=1))
    (out / "recipe.json").write_text(to_recipe(plan, "sound-pass").model_dump_json(indent=1))

    stems = render_stems(plan)
    report: dict[str, Any] = {
        "style": style.name,
        "ranking": [r.model_dump() for r in ranking],
        "moments": len(moments),
        "cues": len(plan.cues),
        "variety_changes": variety_changes,
        "dropped": len(plan.dropped),
        "vacuums": len(plan.vacuums),
        "unknown_event_kinds": unknown,
        "frames_from": policy,
        "frame_field_mismatches": len(mismatched),
        "first_drop_frame": plan.first_drop_frame,
        "music": None
        if music_path is None
        else {"file": music_path.name, "offset_s": music_offset_s, "shareable": music_shareable},
        "provenance": sorted(
            {
                json.dumps(layer.sound.provenance.model_dump(), sort_keys=True)
                for dc in plan.cues
                for layer in dc.cue.layers
            }
        ),
    }
    sdir = out / "stems"
    sdir.mkdir(exist_ok=True)
    checks = [
        check_sync(plan, stems),
        check_repetition(plan),
        check_hierarchy(plan),
        check_hit_variety(plan, ProceduralGenerator()),
    ]
    if music is not None:
        result, bed = mix_pass(music, plan, style, stems=stems)
        checks.append(check_vacuums(plan, bed))
        write_wav(out / "master.wav", result.master, sr, float_format=False)
        for name, ch in result.stems.items():
            write_wav(sdir / f"{name}.wav", ch, sr, float_format=True)
        report.update(
            lufs=round(result.lufs, 2),
            true_peak_db=round(result.true_peak_db, 2),
            gain_db=round(result.gain_db, 2),
            limiter_max_reduction_db=round(result.limiter_max_reduction_db, 2),
        )
    else:
        silent = [fit_length([[0.0]], round(duration_s * sr))[c] for c in range(2)]
        result = master(
            silent, stems, sr, target_lufs=style.loudness_lufs - 6.0, ceiling_db=style.true_peak_db
        )
        write_wav(out / "sfx_only.wav", result.master, sr, float_format=False)
        for name, ch in result.stems.items():
            if name != "music":
                write_wav(sdir / f"{name}.wav", ch, sr, float_format=True)
        report.update(sfx_only_lufs=round(result.lufs, 2))
    report["checks"] = [c.model_dump() for c in checks]

    plan_r = plan_rhythm(mmap, float(fps))
    pics = []
    for m in moments:
        kind = {
            "cut": "cut",
            "impact": "hit",
            "logo": "hit",
            "whip": "whip",
            "text_on": "text_on",
            "text_off": "text_off",
        }.get(m.cls)
        if kind is None or (
            m.importance == "detail"
            and kind in ("cut", "hit", "whip")
            and any(o.frame == m.frame and o is not m for o in moments)
        ):
            continue
        pics.append(
            PictureEvent(
                frame=m.frame,
                kind=kind,
                structural=m.importance == "structural",
                text=m.text,
                label=f"{m.cls} ({'+'.join(m.sources)})",
            )
        )
    vac = max((r.frames for r in style.vacuum.values()), default=0)
    sugg = check_rhythm(
        pics,
        mmap,
        plan_r,
        duration_frames=frames,
        vacuum_frames=vac,
        vacuums=[(v.start_frame, v.hit_frame) for v in plan.vacuums],
    )
    for kind in ("whip", "cut"):
        frames_of = [m.frame for m in moments if m.cls == kind]
        for run in offbeat_runs(frames_of, mmap, fps):
            late = "late" if run.mean_offset_frames > 0 else "early"
            sugg.append(
                Suggestion(
                    kind="offbeat_run",
                    frame=run.frames[0],
                    to_frame=run.suggested_frames[0],
                    severity="consider",
                    message=(
                        f"{len(run.frames)} {kind}s every {run.interval_frames:.1f} f "
                        f"(f{', f'.join(map(str, run.frames))}) sit "
                        f"{abs(run.mean_offset_frames):.1f} f {late} of the beat; lock them to "
                        f"f{', f'.join(map(str, run.suggested_frames))}, or break the run."
                    ),
                )
            )
    sugg.sort(key=lambda s: (s.frame, s.kind))
    (out / "rhythm.json").write_text(json.dumps([s.model_dump() for s in sugg], indent=1))
    (out / "music_map.json").write_text(mmap.model_dump_json(indent=1))
    notes = render_notes(
        title,
        sugg,
        mmap,
        plan_r,
        preamble=(
            f"Style: `{style.name}`. Events: {events_path.name} "
            f"({doc['cuts'][cut_index].get('edl', '')}). {len(plan.cues)} cues, "
            f"{len(plan.vacuums)} vacuums, {len(plan.dropped)} detail moments thinned."
        ),
    )
    (out / "RHYTHM-NOTES.md").write_text(notes)
    report["suggestions"] = len(sugg)
    (out / "report.json").write_text(json.dumps(report, indent=1))
    return report


@sound_app.command("pass")
def pass_cmd(
    events: Annotated[
        Path,
        typer.Option(
            "--events",
            exists=True,
            dir_okay=False,
            help="spectracut.edit-events/1 file (e.g. EDIT-EVENTS.json).",
        ),
    ],
    out: Annotated[Path, typer.Option("--out", file_okay=False, help="Output folder.")],
    music: Annotated[
        Path | None,
        typer.Option(
            "--music", exists=True, dir_okay=False, help="48 kHz WAV; omit for an SFX-only pass."
        ),
    ] = None,
    music_offset: Annotated[
        float,
        typer.Option("--music-offset", help="Seconds the track starts after the timeline start."),
    ] = 0.0,
    style: Annotated[str, typer.Option("--style", help="auto or a style name.")] = "auto",
    brief: Annotated[
        Path | None,
        typer.Option(
            "--brief", exists=True, dir_okay=False, help="Text the style classifier reads."
        ),
    ] = None,
    cut_index: Annotated[
        int, typer.Option("--cut-index", help="Which entry of cuts[] to use.")
    ] = -1,
    private_music: Annotated[
        bool, typer.Option("--private-music", help="Mark the music as not shareable (rights).")
    ] = False,
    frames_from: Annotated[
        str,
        typer.Option(
            "--frames",
            help="picture: first frame at or after each event's t (what the render shows); "
            "field: the events' frame field.",
        ),
    ] = "picture",
) -> None:
    """Design, mix and master a sound pass from picture events and a music track."""
    report = run_pass(
        events,
        out,
        music_path=music,
        music_offset_s=music_offset,
        style_name=style,
        brief=brief.read_text() if brief else "",
        cut_index=cut_index,
        music_shareable=not private_music,
        frames_from=frames_from,
    )
    typer.echo(
        json.dumps(
            {k: report[k] for k in ("style", "cues", "vacuums", "suggestions") if k in report}
            | {k: report[k] for k in ("lufs", "true_peak_db") if k in report}
        )
    )
