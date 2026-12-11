"""Fetch routes. Source API / page requests go through AlterLab's scrape endpoint (POST /api/v1/scrape, ``X-API-Key``).
AlterLab cannot pass binaries (``unsupported_content_type: binary``), so zips / EXRs / GLBs download direct on the render
host. The key is read from ``$ALTERLAB_API_KEY`` or ``~/.config/alterlab/agent.env`` and is never logged."""
from __future__ import annotations
import html, json, os, re, urllib.request
from pathlib import Path
from typing import Callable

KEY_FILE = "~/.config/alterlab/agent.env"
BASE_URL = "https://api.alterlab.io"
UA = "spectracut-assets/0.1"
Transport = Callable[[str, str, dict, bytes | None], tuple[int, bytes]]


class FetchError(RuntimeError):
    pass


def load_alterlab_key(env: dict | None = None, key_file: str = KEY_FILE) -> str | None:
    env = os.environ if env is None else env
    if env.get("ALTERLAB_API_KEY"):
        return env["ALTERLAB_API_KEY"]
    p = Path(key_file).expanduser()
    if p.is_file():
        for line in p.read_text().splitlines():
            m = re.match(r"\s*(?:export\s+)?ALTERLAB_API_KEY\s*=\s*['\"]?([^'\"\s]+)", line)
            if m:
                return m.group(1)
    return None


def default_transport(method: str, url: str, headers: dict, body: bytes | None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, method=method, headers={"User-Agent": UA, **headers})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:  # type: ignore[attr-defined]
        return e.code, e.read()


def _json_from_scrape(resp: dict):
    c = resp.get("content") or {}
    if isinstance(c.get("json"), (dict, list)):
        return c["json"]
    h = c.get("html") or ""
    m = re.search(r"<pre><code>(.*?)</code></pre>", h, re.S)
    txt = html.unescape(m.group(1)) if m else (c.get("text") or "")
    return json.loads(txt)


class AlterLabRoute:
    def __init__(self, key: str, base_url: str = BASE_URL, transport: Transport = default_transport):
        self._key, self.base_url, self.transport = key, base_url.rstrip("/"), transport

    def scrape_json(self, url: str):
        body = json.dumps({"url": url, "mode": "html"}).encode()
        st, raw = self.transport("POST", self.base_url + "/api/v1/scrape",
                                 {"X-API-Key": self._key, "Content-Type": "application/json"}, body)
        if st != 200:
            raise FetchError(f"alterlab scrape HTTP {st} for {url}")
        resp = json.loads(raw)
        if resp.get("status_code", 200) >= 400:
            raise FetchError(f"alterlab upstream {resp.get('status_code')} for {url}")
        return _json_from_scrape(resp)

    def scrape_markdown(self, url: str) -> str:
        body = json.dumps({"url": url, "mode": "html"}).encode()
        st, raw = self.transport("POST", self.base_url + "/api/v1/scrape",
                                 {"X-API-Key": self._key, "Content-Type": "application/json"}, body)
        if st != 200:
            raise FetchError(f"alterlab scrape HTTP {st} for {url}")
        resp = json.loads(raw)
        if resp.get("status_code", 200) >= 400:
            raise FetchError(f"alterlab upstream {resp.get('status_code')} for {url}")
        return (resp.get("content") or {}).get("markdown") or ""

    def scrape_html(self, url: str) -> str:
        """Rendered page HTML through AlterLab (public pages: stock-video sites)."""
        body = json.dumps({"url": url, "mode": "html"}).encode()
        st, raw = self.transport("POST", self.base_url + "/api/v1/scrape",
                                 {"X-API-Key": self._key, "Content-Type": "application/json"}, body)
        if st != 200:
            raise FetchError(f"alterlab scrape HTTP {st} for {url}")
        resp = json.loads(raw)
        if resp.get("status_code", 200) >= 400:
            raise FetchError(f"alterlab upstream {resp.get('status_code')} for {url}")
        return _html_from_scrape(resp)


def _html_from_scrape(resp: dict) -> str:
    return (resp.get("content") or {}).get("html") or ""


class Fetcher:
    """``get_json(url) -> (data, route)``; route is ``alterlab`` or ``direct`` (also ``direct:alterlab-failed``)."""

    def __init__(self, alterlab: AlterLabRoute | None = None, transport: Transport = default_transport,
                 prefer: str = "auto"):
        self.alterlab, self.transport, self.prefer = alterlab, transport, prefer
        if prefer == "auto" and alterlab is None:
            key = load_alterlab_key()
            self.alterlab = AlterLabRoute(key, transport=transport) if key else None
        self.log: list[tuple[str, str]] = []

    def _direct_json(self, url: str):
        st, raw = self.transport("GET", url, {"Accept": "application/json"}, None)
        if st != 200:
            raise FetchError(f"direct HTTP {st} for {url}")
        return json.loads(raw)

    def get_json(self, url: str):
        if self.prefer != "direct" and self.alterlab:
            try:
                d = self.alterlab.scrape_json(url)
                self.log.append((url, "alterlab"))
                return d, "alterlab"
            except Exception as e:  # noqa: BLE001 - fall back, but record it
                d = self._direct_json(url)
                self.log.append((url, "direct:alterlab-failed"))
                return d, "direct:alterlab-failed"
        d = self._direct_json(url)
        self.log.append((url, "direct"))
        return d, "direct"

    def get_html(self, url: str):
        """``(html, route)``. Pages go through AlterLab; there is no direct fallback unless no key exists."""
        if self.prefer != "direct" and self.alterlab:
            h = self.alterlab.scrape_html(url)
            self.log.append((url, "alterlab"))
            return h, "alterlab"
        st, raw = self.transport("GET", url, {"Accept": "text/html"}, None)
        if st != 200:
            raise FetchError(f"direct HTTP {st} for {url}")
        self.log.append((url, "direct"))
        return raw.decode("utf-8", "replace"), "direct"

    def get_markdown(self, url: str):
        """``(markdown, route)`` via AlterLab (needs a key; the markdown is AlterLab's own rendering)."""
        if not self.alterlab:
            raise FetchError("markdown needs an AlterLab key")
        md = self.alterlab.scrape_markdown(url)
        self.log.append((url, "alterlab"))
        return md, "alterlab"
