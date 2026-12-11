"""Palette: distinct sound families per event type, curated from measured features, and the chooser that places them.

Rules (owner brief, 2026-12-11): clicks/ticks for UI and type, weighty impacts and sub drops for explode and end card,
risers into hero moments, airy textures sparingly, at most 3 whooshes in 30 s and every whoosh a different sample;
no sample repeats within 4 s; nothing sounds like its neighbours (greedy farthest-timbre choice).
"""
from __future__ import annotations

import math
import re
import zlib
from dataclasses import dataclass, field

import numpy as np

from .features import Features, timbre_distance
from .library import LibraryEntry

REUSE_S = 4.0
NEVER_REUSE = ("whoosh", "riser", "air")

# Library category pages carry junk; these titles never enter a palette. (Test the pattern: one empty alternative,
# '||', matched every title and silently emptied the palette in production.)
BAD_TITLE = re.compile(
    r"error|negative|wrong|fail|alarm|cash|coin|game|drum|tribal|cartoon|laser|magic|bell|ding|win|lose|bonus|arcade|"
    r"voice|vocal|scream|gun|shot|bomb|fart|chiptune|pixel|notification|confirmation|bleep|reject|water|bubble|kiss|"
    r"sword|horror|guitar|body|ball|mud|heart|human|glass|plank|pile|wd40|8bit|8-bit|snare|dubstep|toy", re.I)
WHOOSHY = re.compile(r"whoosh|woosh|swoosh|swish|riser|sweep|transition|loop", re.I)
HEAVY = re.compile(r"cinematic|boom|bass|impact|hit|sub|trailer|deep|low|thud|slam|dsgn", re.I)
LIGHT = re.compile(r"hit|impact|thump|punch|knock|slam|clap|snap|stomp|thud", re.I)
GLITCHY = re.compile(r"glitch|static|interference|buzz|electric|crackle|signal|data|digital|skipping|scratch", re.I)

FAMILIES = ("key", "click", "tap", "tick", "card", "latch", "glitch", "sub", "impact_heavy", "impact_light", "thud",
            "riser", "whoosh", "air")


@dataclass
class Sound:
    entry: LibraryEntry
    feat: Features

    @property
    def file(self) -> str:
        return self.entry.file

    @property
    def title(self) -> str:
        return self.entry.title


def pick_diverse(cands: list[Sound], n: int, seed_key=lambda s: 0.0) -> list[Sound]:
    """Farthest-point sampling on the timbre fingerprint: the ``n`` most mutually different sounds."""
    if len(cands) <= n:
        return list(cands)
    X = np.array([s.feat.vector() for s in cands])
    X = np.c_[X[:, :-1], X[:, -1] * 10]
    chosen = [int(np.argmax([seed_key(s) for s in cands]))]
    d = np.linalg.norm(X - X[chosen[0]], axis=1)
    while len(chosen) < n:
        i = int(np.argmax(d))
        chosen.append(i)
        d = np.minimum(d, np.linalg.norm(X - X[i], axis=1))
    return [cands[i] for i in chosen]


def build_palette(sounds: list[Sound]) -> dict[str, list[Sound]]:
    ok = [s for s in sounds if not BAD_TITLE.search(s.title)]
    # exact kind (ids are "<kind>_<index>"): a prefix would pull key_mech_* into "key"
    gen = lambda k: [s for s in ok if s.entry.source == "generated" and s.entry.id.rsplit("_", 1)[0] == k]  # noqa: E731
    lib = lambda fam: [s for s in ok if s.entry.source != "generated" and s.entry.family_hint == fam]  # noqa: E731

    def one_shot(s: Sound, dmax=0.6, amax=15) -> bool:
        return s.feat.dur <= dmax and s.feat.attack_ms <= amax and s.feat.peak_t <= 0.05

    ui = lib("ui")
    P: dict[str, list[Sound]] = {}
    P["key"] = gen("key") + pick_diverse([s for s in ui if one_shot(s) and re.search(r"key|type|typing|keyboard", s.title, re.I)], 6)
    P["click"] = gen("trackpad") + pick_diverse([s for s in ui if one_shot(s) and re.search(r"click|mouse|select|trackpad|button", s.title, re.I)], 8)
    P["tap"] = gen("tap") + pick_diverse([s for s in ui if one_shot(s, 0.4) and re.search(r"tap|pop|interface|ui|touch", s.title, re.I)], 6)
    P["tick"] = gen("switch") + pick_diverse([s for s in ui if one_shot(s, 0.3, 8) and s.feat.centroid > 2500], 6)
    P["card"] = gen("card") + pick_diverse([s for s in lib("card") if s.feat.dur <= 1.0 and s.feat.attack_ms <= 40], 4)
    P["latch"] = gen("latch") + pick_diverse([s for s in lib("latch") if s.feat.dur <= 1.6 and s.feat.attack_ms <= 20 and s.feat.peak_t <= 0.06], 4)
    P["glitch"] = pick_diverse([s for s in lib("glitch") if s.feat.dur <= 4.0 and GLITCHY.search(s.title) and not WHOOSHY.search(s.title)], 22)
    imp = [s for s in lib("impact") if 0.2 <= s.feat.dur <= 8 and not WHOOSHY.search(s.title)]
    P["sub"] = sorted([s for s in imp if s.feat.sub >= 0.75 and s.feat.dur >= 0.6 and re.search(r"sub|drop|boom|bass", s.title, re.I)],
                      key=lambda s: -s.feat.sub)[:4]
    P["impact_heavy"] = pick_diverse([s for s in imp if s.feat.sub >= 0.35 and HEAVY.search(s.title) and s not in P["sub"]], 5,
                                     seed_key=lambda s: s.feat.sub * 2 + min(s.feat.dur, 4) / 4)
    used = P["sub"] + P["impact_heavy"]
    P["impact_light"] = pick_diverse([s for s in imp if s not in used and s.feat.dur <= 1.6 and s.feat.sub < 0.75 and LIGHT.search(s.title)], 6)
    used += P["impact_light"]
    P["thud"] = pick_diverse([s for s in lib("impact") + lib("latch") if s.feat.dur <= 1.5 and s.feat.centroid < 2000
                              and s.feat.attack_ms <= 30 and s not in used and LIGHT.search(s.title + " thud")], 6)
    P["riser"] = pick_diverse([s for s in lib("riser") if 1.0 <= s.feat.dur <= 8 and s.feat.rms_peak_t >= 0.6 * s.feat.dur], 4)
    P["whoosh"] = pick_diverse([s for s in lib("whoosh") if 0.3 <= s.feat.dur <= 2.5 and 0.08 <= s.feat.rms_peak_t <= 0.8 * s.feat.dur], 3)
    P["air"] = pick_diverse([s for s in lib("riser") if s.feat.dur >= 2.0 and s not in P["riser"] and s.feat.hi > 0.05], 2)
    return P


@dataclass
class Chooser:
    """Never the same file within ``reuse_s`` (whooshes/risers/air: never twice); among the free sounds of a family,
    the one whose timbre is farthest from everything placed in the last ``reuse_s``."""
    palette: dict[str, list[Sound]]
    reuse_s: float = REUSE_S
    last: dict[str, float] = field(default_factory=dict)
    placed: list[tuple[float, np.ndarray]] = field(default_factory=list)

    def get(self, family: str, t: float, seed: int = 0) -> Sound | None:
        gap = math.inf if family in NEVER_REUSE else self.reuse_s
        free = [s for s in self.palette.get(family, []) if t - self.last.get(s.file, -math.inf) >= gap]
        if not free:
            return None  # skip rather than repeat
        recent = [v for (tt, v) in self.placed if 0 <= t - tt < self.reuse_s]

        def score(i_s):
            i, s = i_s
            if not recent:
                return (zlib.crc32(f"{family}{seed}{i}".encode()) % 1000) / 1000
            v = s.feat.vector()
            return min(timbre_distance(v, r) + 8 * abs(v[-1] - r[-1]) for r in recent)

        s = max(enumerate(free), key=score)[1]
        self.last[s.file] = t
        self.placed.append((t, s.feat.vector()))
        return s
