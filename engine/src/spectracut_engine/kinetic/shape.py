"""Shaping and block layout. The WHOLE string is shaped once (HarfBuzz, kerning on, ligatures off so words map to glyphs);
line breaks only choose which pen positions start a line, so rendered word gaps equal the shaped layout exactly."""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import uharfbuzz as hb

from .models import FACES

FONT_DIR = Path(__file__).parent / "fonts"


def face_path(face: str) -> Path:
    return FONT_DIR / FACES[face][0]


@lru_cache(maxsize=8)
def _font(face: str):
    blob = hb.Blob.from_file_path(str(face_path(face)))
    f = hb.Font(hb.Face(blob))
    return f, f.face.upem


@dataclass
class Shaped:
    text: str
    size: float
    gids: list[int]
    xs: list[float]                  # pen x (px) of each glyph, tracking included
    char_glyph: list[int]            # char index -> glyph index
    end: float                       # pen after the last glyph (tracking of the final glyph removed)
    ascent: float
    descent: float
    cap_height: float


def shape(text: str, face: str, size: float, tracking: float = 0.0) -> Shaped:
    font, upem = _font(face)
    buf = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(font, buf, {"kern": True, "liga": False, "clig": False, "calt": True})
    k = size / upem
    gids, xs, pen, cl = [], [], 0.0, []
    for i, (inf, pos) in enumerate(zip(buf.glyph_infos, buf.glyph_positions)):
        gids.append(inf.codepoint)
        xs.append((pen + pos.x_offset) * k + i * tracking * size)
        cl.append(inf.cluster)
        pen += pos.x_advance
    char_glyph = [0] * len(text)
    for gi, c in enumerate(cl):
        char_glyph[c] = gi
    for ci in range(len(text)):                     # chars merged into a previous cluster
        if ci and char_glyph[ci] == 0 and ci not in cl:
            char_glyph[ci] = char_glyph[ci - 1]
    n = len(gids)
    end = pen * k + max(n - 1, 0) * tracking * size
    ext = font.get_font_extents("ltr")
    cap = 0.0
    try:
        h = font.get_nominal_glyph(ord("H"))
        cap = font.get_glyph_extents(h).y_bearing * k
    except Exception:
        cap = 0.7 * size
    return Shaped(text, size, gids, xs, char_glyph, end, ext.ascender * k, -ext.descender * k, cap)


@dataclass
class WordBox:
    idx: int                         # word index in the block
    text: str
    x: float                         # px, from the block's left edge
    w: float
    gids: list[int]
    gx: list[float]                  # glyph pen x relative to the word's own x
    line: int


@dataclass
class LineBox:
    words: list[WordBox]
    x: float                         # px offset (alignment)
    w: float
    baseline: float                  # px from block top


@dataclass
class BlockLayout:
    lines: list[LineBox]
    w: float
    h: float
    size: float
    ascent: float
    descent: float
    cap_height: float
    shaped: Shaped = field(repr=False, default=None)

    def words(self) -> list[WordBox]:
        return [w for l in self.lines for w in l.words]


def layout_block(text: str, face: str, size: float, tracking: float, max_w: float, leading: float = 1.04,
                 align: str = "left") -> BlockLayout:
    sh = shape(text, face, size, tracking)
    words, i = [], 0
    for wi, w in enumerate(text.split(" ")):
        start = i
        i += len(w) + 1
        if not w:
            continue
        g0, g1 = sh.char_glyph[start], sh.char_glyph[start + len(w) - 1]
        words.append((wi, w, g0, g1))
    boxes = []
    for wi, w, g0, g1 in words:
        x0 = sh.xs[g0]
        # the glyph after a word is its space: its pen starts where the word's last glyph advance ends (+ tracking)
        x1 = sh.xs[g1 + 1] - tracking * size if g1 + 1 < len(sh.xs) else sh.end
        boxes.append((wi, w, g0, g1, x0, x1))
    lines, cur = [], []
    for b in boxes:
        trial = cur + [b]
        if cur and (trial[-1][5] - trial[0][4]) > max_w:
            lines.append(cur)
            cur = [b]
        else:
            cur = trial
    if cur:
        lines.append(cur)
    asc, desc = sh.ascent, sh.descent
    lh = size * leading
    out, wmax = [], 0.0
    for li, ln in enumerate(lines):
        x0 = ln[0][4]
        wl = ln[-1][5] - x0
        wmax = max(wmax, wl)
        wb = []
        for wi, w, g0, g1, bx0, bx1 in ln:
            wb.append(WordBox(wi, w, bx0 - x0, bx1 - bx0, sh.gids[g0:g1 + 1], [x - bx0 for x in sh.xs[g0:g1 + 1]], li))
        out.append(LineBox(wb, 0.0, wl, sh.cap_height + li * lh))
    block_w = max(wmax, 1e-6)
    for l in out:
        l.x = (block_w - l.w) / 2 if align == "center" else 0.0
    h = sh.cap_height + (len(out) - 1) * lh + desc
    return BlockLayout(out, block_w, h, size, asc, desc, sh.cap_height, sh)
