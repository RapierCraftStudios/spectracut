"""Stock-video source adapter (Pexels, Mixkit, Pixabay): search + page parsers, a content pre-screen, and plate records.
All page requests go through AlterLab (``Fetcher.get_html``). These licences are NOT CC0: each record carries the exact
licence name/url, uploader, retrieval date and a saved copy of the licence page. Binary files download on the render host."""
from __future__ import annotations
import datetime as dt, html as _html, json, re
from pathlib import Path
from urllib.parse import quote
from .models import AssetFile, AssetRecord, STOCK_LICENCES, check_stock_licence
from .route import Fetcher

LICENCE_PAGES = {"pexels": "https://www.pexels.com/license/", "mixkit": "https://mixkit.co/license/",
                 "pixabay": "https://pixabay.com/service/license-summary/",
                 "unsplash": "https://unsplash.com/license"}
# words in a title/keywords that suggest content we veto (people, brands, devices, text, editorial)
VETO_WORDS = {"man", "men", "woman", "women", "person", "people", "girl", "boy", "student", "guy", "hand", "hands", "face",
              "child", "kid", "worker", "businessman", "gamer", "laptop", "macbook", "iphone", "phone", "smartphone",
              "monitor", "computer", "screen", "tv", "television", "editorial", "logo", "poster", "painting", "typing",
              "neon", "rgb", "cafe", "coffee"}


def veto_words(text: str) -> list[str]:
    toks = set(re.findall(r"[a-z]+", text.lower()))
    return sorted(toks & VETO_WORDS)


def _ld(h: str) -> list[dict]:
    out = []
    for m in re.finditer(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', h, re.S):
        try:
            d = json.loads(m.group(1))
        except ValueError:
            continue
        out += d.get("@graph", [d]) if isinstance(d, dict) else d
    return out


def _iso_duration(s: str) -> float:
    m = re.match(r"P(?:\d+Y)?(?:\d+M)?(?:\d+D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?", s or "")
    h, mi, sec = (float(x or 0) for x in m.groups()) if m else (0, 0, 0)
    return h * 3600 + mi * 60 + sec


# ---- Pexels ----
def pexels_search_url(q: str, page: int = 1) -> str:
    return f"https://www.pexels.com/search/videos/{quote(q)}/?size=large&orientation=landscape&page={page}"


def parse_pexels_search(h: str) -> list[dict]:
    seen, out = set(), []
    for m in re.finditer(r'href="/video/([a-z0-9-]+?-(\d+))/"', h):
        if m.group(2) in seen:
            continue
        seen.add(m.group(2))
        out.append({"id": m.group(2), "title": m.group(1).rsplit("-", 1)[0].replace("-", " "),
                    "page_url": f"https://www.pexels.com/video/{m.group(1)}/", "source": "pexels"})
    return out


def parse_pexels_video(h: str, page_url: str) -> dict:
    vid = re.search(r"-(\d+)/?$", page_url.rstrip("/")).group(1)
    vo = next((d for d in _ld(h) if d.get("@type") == "VideoObject"), None)
    if not vo:
        raise ValueError("no VideoObject JSON-LD on page")
    full = sorted(set(re.findall(rf"https://videos\.pexels\.com/video-files/{vid}/[^\"'\\ <&]+?\.mp4", h)))
    vf = []
    for u in full:
        m = re.search(r"_(\d+)_(\d+)_(\d+)fps\.mp4$", u)
        if m:
            vf.append({"url": u, "w": int(m.group(1)), "h": int(m.group(2)), "fps": int(m.group(3))})
    vf.sort(key=lambda x: x["w"] * x["h"])
    best = vf[-1] if vf else None
    fps = re.search(r"FPS\s*\n+\s*(\d+(?:\.\d+)?)", _html.unescape(re.sub(r"<[^>]+>", "\n", h)))
    creator = vo.get("creator") or {}
    return {"id": vid, "source": "pexels", "page_url": page_url, "title": vo.get("name", "").replace(" Free Stock Video Footage, Royalty-Free 4K & HD Video Clip", ""),
            "description": vo.get("description", ""), "author": creator.get("name", ""), "author_url": creator.get("url", ""),
            "width": (vo.get("width") or {}).get("value"), "height": (vo.get("height") or {}).get("value"),
            "duration_s": _iso_duration(vo.get("duration", "")), "fps": float(fps.group(1)) if fps else (best or {}).get("fps"),
            "keywords": [k.strip() for k in (vo.get("keywords") or "").split(",") if k.strip()],
            "upload_date": vo.get("uploadDate", ""), "licence_url_page": vo.get("license", ""),
            "download_url": (best or {}).get("url", vo.get("contentUrl", "")), "files": vf, "thumb": vo.get("thumbnailUrl", "")}


# ---- Mixkit ----
def mixkit_search_url(q: str) -> str:
    return f"https://mixkit.co/free-stock-video/{quote(q.strip().replace(' ', '-'))}/"


def parse_mixkit_search(h: str) -> list[dict]:
    seen, out = set(), []
    for m in re.finditer(r'href="(?:https://mixkit\.co)?/free-stock-video/([a-z0-9-]+?-(\d+))/"', h):
        if m.group(2) in seen:
            continue
        seen.add(m.group(2))
        out.append({"id": m.group(2), "title": m.group(1).rsplit("-", 1)[0].replace("-", " "),
                    "page_url": f"https://mixkit.co/free-stock-video/{m.group(1)}/", "source": "mixkit"})
    return out


def parse_mixkit_video(h: str, page_url: str) -> dict:
    vid = re.search(r"-(\d+)/?$", page_url.rstrip("/")).group(1)
    vo = next((d for d in _ld(h) if d.get("@type") == "VideoObject"), None)
    if not vo:
        raise ValueError("no VideoObject JSON-LD on page")
    txt = _html.unescape(re.sub(r"<[^>]+>", "\n", h))
    fps = re.search(r"Frame Rate\s*\n+\s*(\d+(?:\.\d+)?)\s*fps", txt)
    res = sorted({int(x) for x in re.findall(rf"assets\.mixkit\.co/videos/{vid}/{vid}-(\d+)\.mp4", h)})
    top = max(res) if res else 720
    return {"id": vid, "source": "mixkit", "page_url": page_url, "title": vo.get("name", ""), "description": vo.get("description", ""),
            "author": "", "author_url": "", "width": None, "height": top, "duration_s": _iso_duration(vo.get("duration", "")),
            "fps": float(fps.group(1)) if fps else None, "keywords": re.findall(r'rel="tag"[^>]*>([^<]+)<', h),
            "upload_date": vo.get("uploadDate", ""), "licence_url_page": vo.get("license", ""),
            "download_url": f"https://assets.mixkit.co/videos/{vid}/{vid}-{top}.mp4", "files": [], "thumb": vo.get("thumbnailUrl", "")}


# ---- Pixabay ----
def pixabay_search_url(q: str) -> str:
    return f"https://pixabay.com/videos/search/{quote(q)}/?orientation=horizontal&min_width=3840"


def parse_pixabay_search(h: str) -> list[dict]:
    seen, out = set(), []
    for m in re.finditer(r'href="(?:https://pixabay\.com)?/videos/([a-z0-9-]+?-(\d+))/"', h):
        if m.group(2) in seen:
            continue
        seen.add(m.group(2))
        out.append({"id": m.group(2), "title": m.group(1).rsplit("-", 1)[0].replace("-", " "),
                    "page_url": f"https://pixabay.com/videos/{m.group(1)}/", "source": "pixabay"})
    return out


# ---- photos (Pexels, Unsplash; Pixabay photos only list at <=1280 px without login, so they are search-only) ----
def pexels_photo_search_url(q: str) -> str:
    return f"https://www.pexels.com/search/{quote(q)}/?size=large&orientation=landscape"


def parse_pexels_photo_search(h: str) -> list[dict]:
    seen, out = set(), []
    for m in re.finditer(r'href="/photo/([a-z0-9-]+?-(\d+))/"', h):
        if m.group(2) in seen:
            continue
        seen.add(m.group(2))
        out.append({"id": m.group(2), "title": m.group(1).rsplit("-", 1)[0].replace("-", " "),
                    "page_url": f"https://www.pexels.com/photo/{m.group(1)}/", "source": "pexels",
                    "thumb": f"https://images.pexels.com/photos/{m.group(2)}/pexels-photo-{m.group(2)}.jpeg?auto=compress&cs=tinysrgb&w=640"})
    return out


def unsplash_search_url(q: str) -> str:
    return f"https://unsplash.com/s/photos/{quote(q.strip().replace(' ', '-'))}?orientation=landscape"


def parse_unsplash_search(md: str) -> list[dict]:
    """Takes the page's markdown (thumbnail + link pairs); HTML has no stable anchors."""
    seen, out = set(), []
    for m in re.finditer(r"\[!\[([^\]]*)\]\((https://images\.unsplash\.com/photo-[^)\s]+)[^)]*\)\]\(https://unsplash\.com/photos/([A-Za-z0-9_-]+)(?:\s+\"[^\"]*\")?\)", md):
        slug = m.group(3); pid = slug[-11:]   # Unsplash ids are 11 chars and may contain "-"
        if pid in seen:
            continue
        seen.add(pid)
        out.append({"id": pid, "title": m.group(1) or slug, "page_url": f"https://unsplash.com/photos/{slug}", "source": "unsplash",
                    "thumb": m.group(2).replace("w=3000", "w=640")})
    return out


def _px(v) -> int | None:
    if isinstance(v, dict):
        v = v.get("value")
    m = re.match(r"\d+", str(v or ""))
    return int(m.group(0)) if m else None


def parse_photo(h: str, page_url: str, source: str) -> dict:
    """Pexels / Unsplash photo page -> dict (JSON-LD ImageObject; camera EXIF from the Pexels page text when shown)."""
    io = next((d for d in _ld(h) if d.get("@type") == "ImageObject" and d.get("contentUrl")), None)
    if not io:
        raise ValueError("no ImageObject JSON-LD on page")
    cr = io.get("creator") or io.get("author") or {}
    if source == "pexels":
        pid = re.search(r"-(\d+)/?$", page_url.rstrip("/")).group(1)
        dl = io["contentUrl"]
    else:
        pid = page_url.rstrip("/")[-11:]
        base = io["contentUrl"].split("?")[0]
        dl = base + "?ixlib=rb-4.1.0&fm=jpg&q=100"   # no w/h: the original size
    txt = _html.unescape(re.sub(r"<[^>]+>", "\n", h))
    cam = re.search(r"Camera\s*\n+\s*([^\n]+)", txt)
    return {"id": pid, "source": source, "media": "photo", "page_url": page_url, "title": re.sub(r"\s*[·|].*$", "", io.get("name", "")).strip(),
            "description": io.get("description", ""), "author": cr.get("name", ""), "author_url": cr.get("url", ""),
            "width": _px(io.get("width")), "height": _px(io.get("height")), "duration_s": None, "fps": None,
            "keywords": [k.strip() for k in (io.get("keywords") or "").split(",") if k.strip()], "upload_date": io.get("uploadDate", io.get("datePublished", "")),
            "licence_url_page": io.get("license", ""), "download_url": dl, "files": [], "camera": cam.group(1).strip() if cam else "",
            "thumb": (io.get("thumbnail") or {}).get("url", "")}


def search_photos(source: str, q: str, fetcher: Fetcher) -> list[dict]:
    if source == "pexels":
        h, route = fetcher.get_html(pexels_photo_search_url(q)); rows = parse_pexels_photo_search(h)
    elif source == "unsplash":
        md, route = fetcher.get_markdown(unsplash_search_url(q)); rows = parse_unsplash_search(md)
    else:
        raise ValueError(f"photo search not supported for {source}")
    for r in rows:
        r["veto_words"] = veto_words(r["title"]); r["route"] = route
    return rows


def fetch_photo(source: str, page_url: str, fetcher: Fetcher) -> dict:
    h, route = fetcher.get_html(page_url)
    d = parse_photo(h, page_url, source)
    d["route"] = route
    d["veto_words"] = veto_words(" ".join([d["title"], d["description"], *d["keywords"]]))
    return d


PARSE_VIDEO = {"pexels": parse_pexels_video, "mixkit": parse_mixkit_video}


def search(source: str, q: str, fetcher: Fetcher) -> list[dict]:
    h, route = fetcher.get_html({"pexels": pexels_search_url, "mixkit": mixkit_search_url, "pixabay": pixabay_search_url}[source](q))
    rows = {"pexels": parse_pexels_search, "mixkit": parse_mixkit_search, "pixabay": parse_pixabay_search}[source](h)
    for r in rows:
        r["veto_words"] = veto_words(r["title"]); r["route"] = route
    return rows


def fetch_video(source: str, page_url: str, fetcher: Fetcher) -> dict:
    h, route = fetcher.get_html(page_url)
    d = PARSE_VIDEO[source](h, page_url)
    d["route"] = route
    d["veto_words"] = veto_words(" ".join([d["title"], d["description"], *d["keywords"]]))
    return d


def save_licence_page(source: str, fetcher: Fetcher, dest_dir: str | Path) -> Path:
    """Save a copy of the source's licence page (HTML via AlterLab); returns the file path."""
    check_stock_licence(source)
    h, _ = fetcher.get_html(LICENCE_PAGES[source])
    p = Path(dest_dir); p.mkdir(parents=True, exist_ok=True)
    f = p / f"licence-{source}-{dt.date.today().isoformat()}.html"
    f.write_text(h)
    return f


def plate_record(d: dict, role: str = "plate", licence_copy: str = "", verdict: str = "", notes: str = "") -> AssetRecord:
    """AssetRecord(kind='plate') from a parsed page dict; the licence gate allows only the three stock sources."""
    ext = d["download_url"].split("?")[0].rsplit("/", 1)[-1]
    if d.get("media") == "photo" and d["source"] == "unsplash":
        ext = f"unsplash-{d['id']}.jpg"
    elif d.get("media") == "photo":
        ext = f"pexels-photo-{d['id']}.jpeg"
    res = f"{d['width']}x{d['height']}" if d.get("width") else f"{d.get('height')}p"
    return AssetRecord(
        id=d["id"], source=d["source"], kind="plate", name=d["title"], role=role, page_url=d["page_url"], author=d.get("author", ""),
        resolution=res, media=d.get("media", "video"), preview_url=d.get("thumb", ""), files=[AssetFile(role=d.get("media", "video"), url=d["download_url"], rel_path=ext)],
        metadata_route=d.get("route", "alterlab"), retrieved=dt.date.today().isoformat(), licence_copy=licence_copy,
        fps=d.get("fps"), duration_s=d.get("duration_s"), tags=d.get("keywords", []), verdict=verdict,
        notes=notes or (f"uploader {d.get('author','?')} {d.get('author_url','')}; " if d.get("author") else ""))
