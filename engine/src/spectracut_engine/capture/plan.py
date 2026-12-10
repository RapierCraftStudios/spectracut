"""Turn a CaptureJob into the flat capture list the Node runner executes (screens x states x devices x themes)."""
from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from .models import CaptureJob, DeviceViewport, ScreenRecipe, ThemeSpec, host_allowed


def theme_runner_config(theme: ThemeSpec) -> dict:
    """Mechanism -> concrete runner instructions.

    color_scheme   -> browser context prefers-color-scheme
    storage        -> init script writing key/value to local/sessionStorage before any page script
    query          -> parameter appended to every navigation URL
    html_class     -> class added to <html>
    html_attribute -> attribute set on <html>
    ``color_scheme`` on any theme is additionally passed to the context.
    """
    cfg: dict = {"name": theme.name, "color_scheme": theme.color_scheme, "storage": None, "query": None,
                 "html_class": None, "html_attr": None}
    m = theme.mechanism
    if m == "color_scheme":
        cfg["color_scheme"] = theme.value
    elif m == "storage":
        cfg["storage"] = {"area": theme.storage_area, "key": theme.key, "value": theme.value}
    elif m == "query":
        cfg["query"] = {"key": theme.key, "value": theme.value}
    elif m == "html_class":
        cfg["html_class"] = theme.value
    elif m == "html_attribute":
        cfg["html_attr"] = {"key": theme.key, "value": theme.value}
    return cfg


def screen_url(job: CaptureJob, screen: ScreenRecipe) -> str:
    url = screen.url or urljoin(job.base_url.rstrip("/") + "/", (screen.route or "").lstrip("/"))
    if not host_allowed(url, job.allow_hosts):
        raise ValueError(f"screen {screen.name!r} resolves to {url!r}, outside allow_hosts")
    return url


def with_query(url: str, key: str, value: str) -> str:
    p = urlsplit(url)
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if k != key] + [(key, value)]
    return urlunsplit((p.scheme, p.netloc, p.path, urlencode(q), p.fragment))


def capture_id(screen: str, state: str, device: str, theme: str) -> str:
    return f"{screen}__{state}__{device}__{theme}"


def _device(d: DeviceViewport) -> dict:
    return {"name": d.name, "width": d.width, "height": d.height, "scale": d.scale, "mobile": d.mobile}


def plan(job: CaptureJob) -> dict:
    """The runner job: a JSON-serialisable dict with one entry per capture. Deterministic order (screen, state, device, theme)."""
    captures = []
    for s in job.screens:
        url = screen_url(job, s)
        states = s.states or [None]
        for st in states:
            sname = st.name if st else "default"
            for d in job.devices:
                for t in job.themes:
                    tc = theme_runner_config(t)
                    start = with_query(url, tc["query"]["key"], tc["query"]["value"]) if tc["query"] else url
                    captures.append({
                        "id": capture_id(s.name, sname, d.name, t.name),
                        "screen": s.name, "state": sname, "device": _device(d), "theme": tc,
                        "url": start,
                        "steps": [x.model_dump(exclude_none=True) for x in s.steps]
                                 + [x.model_dump(exclude_none=True) for x in (st.steps if st else [])],
                        "wait_for": (st.wait_for.model_dump(exclude_none=True) if st and st.wait_for
                                     else s.wait_for.model_dump(exclude_none=True) if s.wait_for else None),
                        "hero_region": s.hero_region.model_dump() if s.hero_region else None,
                        "redact": s.redact, "full_page": s.full_page,
                    })
    b = job.browser
    return {
        "job": job.name, "allow_hosts": job.allow_hosts, "fixtures": job.fixtures, "route_fixtures": job.route_fixtures,
        "browser": {"executable_path": b.executable_path, "playwright_module": b.playwright_module, "args": b.args,
                    "timezone": b.timezone, "locale": b.locale, "settle_busy_ms": b.settle_busy_ms},
        "captures": captures,
    }
