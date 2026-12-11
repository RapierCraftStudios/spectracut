"""Generic neutral-copy demo timelines (placeholder text, no production copy). Used by the smoke tests and as templates:
``demo("hits"|"masks"|"system", fmt)``."""
from __future__ import annotations

from .models import Line, Ride, Rule, Shift, Style, Timeline, Transition
from .track import TrackData

BPM = 112.0


def synthetic_beats(duration: float, bpm: float = BPM, bar: int = 4):
    p = 60.0 / bpm
    n = int(duration / p) + 1
    beats = [round(i * p, 3) for i in range(n)]
    return beats, beats[::bar]


def synthetic_track(duration: float, fps: float = 24.0) -> TrackData:
    """A slow handheld-ish dolly with a drift, standing in for a solved plate."""
    import math
    fr = []
    for i in range(int(duration * fps) + 1):
        t = i / fps
        fr.append((0.035 * math.sin(t * 0.9) + 0.01 * t, 0.012 * math.sin(t * 1.7), 1.0 + 0.01 * t, 0.4 * math.sin(t * 0.6)))
    return TrackData(fps=fps, frames=fr, source="synthetic")


def _base(kind: str, fmt: str, duration: float) -> dict:
    beats, downs = synthetic_beats(duration + 1)
    return dict(name=f"demo-{kind}", format=fmt, duration=duration, beats=beats, downbeats=downs, accents=[], subdivide=4)


def demo(kind: str, fmt: str = "16:9", duration: float = 8.0) -> Timeline:
    b = _base(kind, fmt, duration)
    p = 60.0 / BPM
    portrait = fmt == "9:16"
    head = Style(face="semibold", size=0.118 if portrait else 0.062, tracking=-0.02)
    claim = Style(face="semibold", size=0.125 if portrait else 0.085, tracking=-0.025, leading=1.0)
    cap = Style(face="text", size=0.045 if portrait else 0.03, tracking=0.0, leading=1.25, color="#f4f5f7")
    styles = {"head": head, "claim": claim, "caption": cap}
    y_head = 0.30 if portrait else 0.32
    if kind == "hits":
        hit = Transition(kind="hit", dur_f=6, ease="out_quint", scale_from=1.35, tracking_from=0.12)
        L = [
            Line(id="l1", text="Placeholder line one goes here.", t_in=p * 0, t_out=p * 4, y=y_head, span=12, enter=hit,
                 word_at=[round(p * k / 2, 3) for k in range(5)]),
            Line(id="l2", text="Second statement, short.", t_in=p * 4, t_out=p * 8, y=y_head, span=12, enter=hit,
                 word_at=[round(p * (4 + k / 2), 3) for k in range(3)], accent_word=2),
            Line(id="l3", text="A held claim sits still.", role="claim", style="claim", t_in=p * 8, t_out=p * 14, y=y_head, span=12,
                 enter=hit, word_at=[round(p * (8 + k / 2), 3) for k in range(5)]),
        ]
        return Timeline(**b, styles=styles, lines=L, cuts=[p * 8 + 1.0])
    if kind == "masks":
        rise = Transition(kind="rise", dur_f=20, stagger_f=3, ease="in_out_cubic", direction="up")
        out = Transition(kind="rise", dur_f=14, ease="in_out_cubic", direction="up")
        wipe = Transition(kind="wipe", dur_f=18, ease="in_out_quint", direction="right")
        wout = Transition(kind="wipe", dur_f=14, ease="in_out_cubic", direction="right")
        tr = synthetic_track(duration + 1)
        L = [
            Line(id="l1", text="Placeholder line one goes here.", t_in=0.0, t_out=p * 4, y=y_head, enter=rise, exit=out,
                 ride=Ride(depth=1.6, release_t=p * 3, release_f=10)),
            Line(id="l2", text="Second statement, short.", t_in=p * 4, t_out=p * 8, y=y_head, enter=wipe, exit=wout,
                 ride=Ride(depth=1.0, release_t=p * 6, release_f=10)),
            Line(id="l3", text="A held claim sits still.", role="claim", style="claim", t_in=p * 8, t_out=p * 14, y=y_head, enter=rise,
                 ride=Ride(depth=1.2, release_t=p * 9, release_f=10)),
        ]
        R = [Rule(id="r1", t_in=p * 10, t_out=p * 14, x0=0.08 if not portrait else 0.06, x1=0.3 if not portrait else 0.4,
                  y=0.78 if not portrait else 0.72, accent=True, enter=Transition(kind="wipe", dur_f=14, ease="in_out_cubic", direction="right"))]
        return Timeline(**b, styles=styles, lines=L, rules=R, track=tr.model_dump())
    if kind == "system":
        mv = 0.9 if portrait else 1.0
        L = [
            Line(id="l1", text="Placeholder line one goes here.", t_in=0.0, t_out=p * 4, y=y_head, world=True, world_xy=(0, 0)),
            Line(id="l2", text="Second statement, short.", t_in=0.0, t_out=p * 8, y=y_head, world=True, world_xy=(0, mv)),
            Line(id="l3", text="A held claim sits still.", role="claim", style="claim", t_in=0.0, t_out=p * 14, y=y_head, world=True,
                 world_xy=(0, 2 * mv), accent_word=3),
        ]
        S = [Shift(t=p * 4, dur_f=12, dy=mv), Shift(t=p * 8, dur_f=12, dy=mv)]
        return Timeline(**b, styles=styles, lines=L, shifts=S)
    raise ValueError(kind)
