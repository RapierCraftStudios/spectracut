"""Licence-clean SFX library: harvest, verify, record provenance, write the manifest.

Policy (owner brief, 2026-12-11, for commercial ads):
- Mixkit, "Mixkit Sound Effects Free License": commercial use incl. online marketing ads and social video, no
  attribution; an item may NOT be redistributed on its own. Keep raw files out of repos and review pages.
- Freesound: CC0 1.0 only by default. The licence is re-checked on each sound's own page, not trusted from search.
  CC-BY is accepted only with ``allow_cc_by=True`` and then carries a mandatory credit line.
- Never: BBC Sound Effects archive (non-commercial), any NC/ND licence.
- Pixabay and Sonniss refuse automated download (HTTP 403); they are not harvested.

Every entry records source, page, download URL, licence, attribution, author and sha256. A download that is not
audio (an HTML error page saved as .wav happened twice in production) is rejected.

Harvested from productions/agent-ready-ad/sound/harvest.py.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Iterable

from pydantic import BaseModel

MIXKIT_LICENCE = "Mixkit Sound Effects Free License (https://mixkit.co/license/#sfxFree)"
CC0_URL = "http://creativecommons.org/publicdomain/zero/1.0/"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"

# category or query -> family hint
MIXKIT_CATEGORIES = {
    "click": "ui", "mouse": "ui", "keyboard": "ui", "tap": "ui", "interface": "ui", "type": "ui",
    "camera": "ui", "lock": "latch", "metal": "latch", "paper": "card", "page": "card",
    "glitch": "glitch", "static": "glitch", "high-tech": "glitch", "technology": "glitch",
    "impact": "impact", "hit": "impact", "boom": "impact", "cinematic": "impact", "thud": "impact", "drop": "impact",
    "whoosh": "whoosh", "swoosh": "whoosh", "swish": "whoosh", "transition": "whoosh",
    "swell": "riser", "sweep": "riser",
}
FREESOUND_QUERIES = {
    "trackpad click": "ui", "mechanical keyboard single key": "ui", "switch click": "ui", "ui tap": "ui",
    "metal latch": "latch", "card flip": "card", "paper flip": "card",
    "sub drop": "impact", "cinematic impact": "impact", "riser": "riser", "reverse swell": "riser",
    "glitch": "glitch", "data glitch": "glitch",
}

Fetch = Callable[[str], bytes]


class LibraryEntry(BaseModel):
    source: str                      # mixkit | freesound | generated
    id: str
    file: str                        # file name inside the library folder
    title: str = ""
    family_hint: str = ""
    url: str = ""                    # download URL (or generator path)
    page: str = ""                   # licence / sound page
    licence: str
    attribution: str = "not required"
    author: str = ""
    sha256: str = ""
    quality: str = ""

    @property
    def credit_required(self) -> bool:
        return "by" in licence_kind(self.licence) and "cc0" not in licence_kind(self.licence)


class LicenceError(ValueError):
    pass


def licence_kind(licence: str) -> str:
    s = licence.lower()
    if "mixkit" in s:
        return "mixkit-sfx-free"
    if "publicdomain/zero" in s or "cc0" in s:
        return "cc0"
    if "/by-nc" in s or "-nc" in s or "noncommercial" in s or "non-commercial" in s:
        return "cc-by-nc"
    if "/by-nd" in s or "-nd" in s:
        return "cc-by-nd"
    if "/by/" in s or "cc-by" in s or "attribution" in s:
        return "cc-by"
    if "own work" in s or "procedural" in s:
        return "own"
    return "unknown"


def check_licence(e: LibraryEntry, allow_cc_by: bool = False) -> None:
    """Raise LicenceError unless the entry may be used in a commercial ad."""
    if "bbc" in (e.source + e.page + e.url).lower():
        raise LicenceError(f"{e.file}: BBC Sound Effects are non-commercial only")
    k = licence_kind(e.licence)
    if k in ("mixkit-sfx-free", "cc0", "own"):
        return
    if k == "cc-by" and allow_cc_by:
        if not e.author or e.attribution in ("", "not required"):
            raise LicenceError(f"{e.file}: CC-BY needs an author and a credit line")
        return
    raise LicenceError(f"{e.file}: licence not allowed for commercial use ({e.licence!r} -> {k})")


AUDIO_MAGIC = (b"RIFF", b"ID3", b"OggS", b"fLaC", b"FORM")


def is_audio(data: bytes) -> bool:
    """True for WAV/AIFF/MP3/Ogg/FLAC bytes; False for HTML error pages and other junk."""
    if len(data) < 64:
        return False
    if data[:4] in AUDIO_MAGIC or data[:3] == b"ID3":
        return True
    return data[0] == 0xFF and (data[1] & 0xE0) == 0xE0  # MPEG audio frame sync


def sha256_file(p: str | Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def http_fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.read()


def _save(lib: Path, name: str, data: bytes) -> str | None:
    if not is_audio(data):
        return None
    (lib / name).write_bytes(data)
    return sha256_file(lib / name)


def harvest_mixkit(lib: str | Path, categories: dict[str, str] | None = None, per_category: int = 10,
                   max_seconds: float = 8.0, fetch: Fetch = http_fetch, pause_s: float = 0.4,
                   known: Iterable[LibraryEntry] = ()) -> list[LibraryEntry]:
    lib = Path(lib)
    lib.mkdir(parents=True, exist_ok=True)
    seen = {(e.source, e.id) for e in known}
    out: list[LibraryEntry] = []
    for cat, fam in (categories or MIXKIT_CATEGORIES).items():
        page = f"https://mixkit.co/free-sound-effects/{cat}/"
        try:
            h = fetch(page).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001 - a missing category must not stop the harvest
            continue
        n = 0
        for m in re.finditer(r'data-audio-player-item-id-value="(\d+)"', h):
            iid = m.group(1)
            if ("mixkit", iid) in seen:
                continue
            seg = h[m.start(): m.start() + 4000]
            t = re.findall(r"<h2[^>]*>(.*?)</h2>", seg, re.S)
            dur = re.findall(r'data-test-id="duration">\s*([\d:]+)', seg)
            title = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", t[0])).strip()) if t else ""
            mm, ss = (dur[0].split(":") + ["0"])[:2] if dur else ("0", "0")
            if int(mm) * 60 + int(ss) > max_seconds:
                continue
            url = f"https://assets.mixkit.co/active_storage/sfx/{iid}/{iid}.wav"
            try:
                digest = _save(lib, f"mixkit_{iid}.wav", fetch(url))
            except Exception:  # noqa: BLE001
                continue
            if not digest:
                continue
            seen.add(("mixkit", iid))
            out.append(LibraryEntry(source="mixkit", id=iid, file=f"mixkit_{iid}.wav", title=title, family_hint=fam,
                                    url=url, page=page, licence=MIXKIT_LICENCE, sha256=digest))
            n += 1
            time.sleep(pause_s)
            if n >= per_category:
                break
    return out


def harvest_freesound(lib: str | Path, queries: dict[str, str] | None = None, per_query: int = 10,
                      max_seconds: float = 8.0, fetch: Fetch = http_fetch, pause_s: float = 1.0,
                      known: Iterable[LibraryEntry] = ()) -> list[LibraryEntry]:
    """CC0 sounds via the public search (filtered to CC0) and each sound page (licence re-checked there).
    Without an API key only the HQ preview MP3 is downloadable; that is recorded in ``quality``."""
    lib = Path(lib)
    lib.mkdir(parents=True, exist_ok=True)
    seen = {(e.source, e.id) for e in known}
    out: list[LibraryEntry] = []
    for q, fam in (queries or FREESOUND_QUERIES).items():
        url = "https://freesound.org/search/?" + urllib.parse.urlencode(
            {"q": q, "f": f'license:"Creative Commons 0" duration:[0 TO {int(max_seconds)}]', "s": "Rating (highest first)"})
        try:
            h = fetch(url).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            continue
        n = 0
        for m in re.finditer(r'href="/people/([^/"]+)/sounds/(\d+)/"', h):
            user, sid = m.group(1), m.group(2)
            if ("freesound", sid) in seen:
                continue
            sp = f"https://freesound.org/people/{user}/sounds/{sid}/"
            try:
                s = fetch(sp).decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                continue
            lic = re.findall(r'href="(https?://creativecommons\.org/[^"]+)"', s)
            if not lic or "publicdomain/zero" not in lic[0]:
                continue  # CC0 only, checked on the sound's own page
            prev = re.findall(r'(https://cdn\.freesound\.org/previews/[^"]+-hq\.mp3)', s)
            name = re.findall(r'<meta property="og:title" content="([^"]+)"', s)
            if not prev:
                continue
            try:
                digest = _save(lib, f"freesound_{sid}.mp3", fetch(prev[0]))
            except Exception:  # noqa: BLE001
                continue
            if not digest:
                continue
            seen.add(("freesound", sid))
            out.append(LibraryEntry(source="freesound", id=sid, file=f"freesound_{sid}.mp3",
                                    title=html.unescape(name[0]) if name else "", family_hint=fam, url=prev[0], page=sp,
                                    author=user, licence=f"CC0 1.0 ({lic[0]})",
                                    attribution=f"not required (CC0); credit kept: {user}", sha256=digest,
                                    quality="Freesound HQ preview MP3 (original needs an account)"))
            n += 1
            time.sleep(pause_s)
            if n >= per_query:
                break
    return out


def load_entries(path: str | Path) -> list[LibraryEntry]:
    """Read a library index (``library.json``); also accepts the production's candidates.json/generated.json."""
    rows = json.loads(Path(path).read_text())
    return [LibraryEntry(**{k: v for k, v in r.items() if k in LibraryEntry.model_fields} | {"id": str(r["id"])}) for r in rows]


def save_entries(path: str | Path, entries: Iterable[LibraryEntry]) -> None:
    Path(path).write_text(json.dumps([e.model_dump() for e in entries], indent=1))


def verify_library(lib: str | Path, entries: Iterable[LibraryEntry], allow_cc_by: bool = False) -> list[str]:
    """Problems that block use: missing file, non-audio bytes, checksum drift, disallowed licence."""
    lib = Path(lib)
    errs = []
    for e in entries:
        p = lib / e.file
        if not p.exists():
            errs.append(f"{e.file}: missing")
            continue
        if not is_audio(p.read_bytes()[:256] + b"\0" * 64):
            errs.append(f"{e.file}: not audio")
        if e.sha256 and sha256_file(p) != e.sha256:
            errs.append(f"{e.file}: sha256 changed")
        try:
            check_licence(e, allow_cc_by)
        except LicenceError as x:
            errs.append(str(x))
    return errs


def write_manifest(out_dir: str | Path, entries: Iterable[LibraryEntry], uses: dict[str, int] | None = None,
                   title: str = "Sound manifest") -> tuple[Path, Path]:
    """manifest.json + manifest.md: every sound with source page, licence, attribution, sha256 and how often it is used.
    With ``uses`` only the sounds actually used are listed."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    uses = uses or {}
    rows = [dict(e.model_dump(), uses=uses.get(e.file, 0)) for e in entries]
    if uses:
        rows = [r for r in rows if r["uses"]]
    js = out_dir / "manifest.json"
    js.write_text(json.dumps(rows, indent=1))
    by = {}
    for r in rows:
        by[r["source"]] = by.get(r["source"], 0) + 1
    credits = [r for r in rows if licence_kind(r["licence"]) == "cc-by"]
    md = [f"# {title}", "", f"{len(rows)} sounds: " + ", ".join(f"{k} {v}" for k, v in sorted(by.items())) + ".",
          "Credits required: " + ("; ".join(f"{r['title']} by {r['author']} ({r['licence']})" for r in credits) if credits else "none") + ".",
          "Mixkit items may not be redistributed on their own: keep raw files out of repos and review pages.", "",
          "| file | family | title | source | licence | attribution | sha256 | uses |", "|---|---|---|---|---|---|---|---|"]
    for r in sorted(rows, key=lambda r: (-r["uses"], r["source"], r["file"])):
        md.append(f"| {r['file']} | {r['family_hint']} | {r['title']} | [{r['source']}]({r['page'] or r['url']}) | {r['licence']} | "
                  f"{r['attribution']} | {r['sha256'][:12]} | {r['uses']} |")
    mdp = out_dir / "manifest.md"
    mdp.write_text("\n".join(md) + "\n")
    return js, mdp
