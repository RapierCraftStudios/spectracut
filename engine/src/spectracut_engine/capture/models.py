"""Typed models for the capture module: recipes (what to capture), the job matrix, and the ScreenSet manifest."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------- steps

class Goto(_M):
    op: Literal["goto"] = "goto"
    url: str


class Click(_M):
    op: Literal["click"] = "click"
    selector: str


class Type(_M):
    op: Literal["type"] = "type"
    selector: str
    text: str
    clear: bool = True


class Press(_M):
    op: Literal["press"] = "press"
    key: str
    selector: str | None = None


class Eval(_M):
    op: Literal["eval"] = "eval"
    script: str  # JS expression evaluated in the page


class Wait(_M):
    op: Literal["wait"] = "wait"
    ms: int = Field(ge=0, le=120_000)


class SetStorage(_M):
    op: Literal["set_storage"] = "set_storage"
    key: str
    value: str
    area: Literal["local", "session"] = "local"
    reload: bool = False


class Scroll(_M):
    op: Literal["scroll"] = "scroll"
    selector: str | None = None  # scroll this element into view
    y: int | None = None         # or scroll the window to this CSS px offset

    @model_validator(mode="after")
    def _one(self):
        if (self.selector is None) == (self.y is None):
            raise ValueError("scroll needs exactly one of selector or y")
        return self


Step = Annotated[Goto | Click | Type | Press | Eval | Wait | SetStorage | Scroll, Field(discriminator="op")]


class WaitFor(_M):
    selector: str | None = None
    function: str | None = None  # JS predicate evaluated in the page until truthy
    timeout_ms: int = 15_000

    @model_validator(mode="after")
    def _one(self):
        if (self.selector is None) == (self.function is None):
            raise ValueError("wait_for needs exactly one of selector or function")
        return self


class Region(_M):
    """Hero region in CSS px of the viewport; the PNG is clipped to it and metrics are limited to it."""
    x: float = Field(ge=0)
    y: float = Field(ge=0)
    width: float = Field(gt=0)
    height: float = Field(gt=0)


class ScreenState(_M):
    """One candidate hero state of a screen (e.g. 'populated', 'filter open'). Curation picks the best per screen x theme."""
    name: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    steps: list[Step] = []
    wait_for: WaitFor | None = None


class ScreenRecipe(_M):
    name: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    url: str | None = None
    route: str | None = None
    steps: list[Step] = []
    wait_for: WaitFor | None = None
    hero_region: Region | None = None
    redact: list[str] = []          # CSS selectors blurred before capture
    states: list[ScreenState] = []  # empty -> a single 'default' state
    full_page: bool = False

    @model_validator(mode="after")
    def _where(self):
        if (self.url is None) == (self.route is None):
            raise ValueError("screen needs exactly one of url or route")
        names = [s.name for s in self.states]
        if len(set(names)) != len(names):
            raise ValueError("duplicate state names")
        return self


# ---------------------------------------------------------------- devices and themes

class DeviceViewport(_M):
    name: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    scale: float = Field(gt=0)
    mobile: bool = False

    @property
    def pixel_size(self) -> tuple[int, int]:
        return round(self.width * self.scale), round(self.height * self.scale)


DEVICES: dict[str, DeviceViewport] = {
    "laptop": DeviceViewport(name="laptop", width=1728, height=1117, scale=2),
    "tablet": DeviceViewport(name="tablet", width=1376, height=1032, scale=2),
    "phone": DeviceViewport(name="phone", width=402, height=874, scale=3, mobile=True),
    "monitor": DeviceViewport(name="monitor", width=2560, height=1440, scale=2),
}


class ThemeSpec(_M):
    """How a product switches theme. ``color_scheme`` (if set) is always applied to the browser context as well."""
    name: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    mechanism: Literal["color_scheme", "storage", "query", "html_class", "html_attribute"]
    key: str | None = None    # storage key / query param / attribute name
    value: str | None = None  # color scheme, storage value, query value, class name, attribute value
    color_scheme: Literal["light", "dark"] | None = None
    storage_area: Literal["local", "session"] = "local"

    @model_validator(mode="after")
    def _check(self):
        m = self.mechanism
        if m == "color_scheme":
            if self.value not in ("light", "dark"):
                raise ValueError("color_scheme mechanism needs value 'light' or 'dark'")
        elif m in ("storage", "query", "html_attribute"):
            if not self.key or self.value is None:
                raise ValueError(f"{m} mechanism needs key and value")
        elif m == "html_class":
            if not self.value:
                raise ValueError("html_class mechanism needs value (the class name)")
        return self


# ---------------------------------------------------------------- job

class BrowserSpec(_M):
    executable_path: str | None = None    # else $SPECTRACUT_CHROMIUM on the runner host, else Playwright's own
    playwright_module: str | None = None  # path/name of playwright(-core); else $PLAYWRIGHT_MODULE
    args: list[str] = ["--font-render-hinting=none"]
    timezone: str = "UTC"
    locale: str = "en-US"
    settle_busy_ms: int = Field(default=3000, ge=0)  # wait up to this long for busy indicators to clear


class CaptureJob(_M):
    name: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    base_url: str
    allow_hosts: list[str] = Field(min_length=1)  # 'host' (any port) or 'host:port'; sandbox guard
    screens: list[ScreenRecipe] = Field(min_length=1)
    devices: list[DeviceViewport] = Field(min_length=1)
    themes: list[ThemeSpec] = Field(min_length=1)
    fixtures: dict[str, Any] = {}        # injected as window.__FIXTURES__ before any page script
    route_fixtures: dict[str, Any] = {}  # glob -> JSON body served instead of the network
    browser: BrowserSpec = BrowserSpec()

    @model_validator(mode="before")
    @classmethod
    def _presets(cls, v):
        if isinstance(v, dict) and isinstance(v.get("devices"), list):
            v = {**v, "devices": [DEVICES[d] if isinstance(d, str) and d in DEVICES else d for d in v["devices"]]}
        return v

    @model_validator(mode="after")
    def _guard(self):
        if not host_allowed(self.base_url, self.allow_hosts):
            raise ValueError(f"base_url {self.base_url!r} is not in allow_hosts {self.allow_hosts}")
        for s in self.screens:
            if s.url and not host_allowed(s.url, self.allow_hosts):
                raise ValueError(f"screen {s.name!r} url {s.url!r} is not in allow_hosts")
        for label, seq in (("screens", [s.name for s in self.screens]), ("devices", [d.name for d in self.devices]),
                           ("themes", [t.name for t in self.themes])):
            if len(set(seq)) != len(seq):
                raise ValueError(f"duplicate {label} names")
        return self


def host_allowed(url: str, allow_hosts: list[str]) -> bool:
    """Sandbox guard. Only http(s) URLs whose host (or host:port) is listed are allowed."""
    p = urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        return False
    host = p.hostname.lower()
    port = p.port or (443 if p.scheme == "https" else 80)
    for a in allow_hosts:
        a = a.lower().strip()
        if ":" not in a:
            if a == host:
                return True
        elif a == f"{host}:{port}":
            return True
    return False


# ---------------------------------------------------------------- outputs

class TextStats(_M):
    count: int = 0
    min: float = 0
    p10: float = 0
    median: float = 0


class Metrics(_M):
    """Collected in-page by the runner. Font sizes are in DEVICE pixels (CSS px x deviceScaleFactor)."""
    font_px: TextStats = TextStats()
    contrast: TextStats = TextStats()  # WCAG-style ratio, text vs nearest opaque background (approximate)
    busy_count: int = 0
    busy_samples: list[str] = []
    density: float = 0.0               # 0..1 share of the above-the-fold grid holding content
    settled: bool = True               # busy indicators cleared within settle_busy_ms
    errors: list[str] = []


class Verdict(_M):
    status: Literal["unrated", "pass", "fail"] = "unrated"
    reasons: list[str] = []
    score: float = 0.0
    per_usage: dict[str, float] = {}  # usage name -> effective median text height (px) at that display size


class CaptureRecord(_M):
    id: str
    screen: str
    state: str = "default"
    device: str
    theme: str
    file: str            # path relative to the ScreenSet root
    sha256: str
    width: int
    height: int
    scale: float = 1
    url: str = ""
    metrics: Metrics = Metrics()
    verdict: Verdict = Verdict()
    picked: bool = False


class ScreenSet(_M):
    job: str
    captures: list[CaptureRecord] = []
    root: str = "."      # directory the capture files are relative to (set on load)

    def get(self, screen: str, theme: str, device: str) -> list[CaptureRecord]:
        return [c for c in self.captures if (c.screen, c.theme, c.device) == (screen, theme, device)]

    @classmethod
    def load(cls, path) -> "ScreenSet":
        p = Path(path)
        s = cls.model_validate_json(p.read_text())
        return s.model_copy(update={"root": str(p.parent)})

    def save(self, path) -> None:
        Path(path).write_text(self.model_dump_json(indent=2, exclude={"root"}))
