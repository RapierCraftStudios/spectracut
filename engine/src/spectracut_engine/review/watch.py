"""Poll a farm output folder and publish finished files to a review item (the ``publish_renders.sh`` pattern).

A file is fetched only once its size has been identical for ``polls`` consecutive polls (the renderer is done
writing it). Listing and fetching are injected, so the loop is testable without a network.
"""
from __future__ import annotations

import fnmatch
import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import ops
from .store import load, media_dir


@dataclass(frozen=True)
class RemoteFile:
    name: str
    size: int


Lister = Callable[[], list[RemoteFile]]
Fetcher = Callable[[str, Path], None]  # (remote name, local destination path)


class StableTracker:
    """Reports each file once, after its size has been seen unchanged ``polls`` times in a row."""

    def __init__(self, polls: int = 2):
        self.polls = max(1, polls)
        self._seen: dict[str, tuple[int, int]] = {}  # name -> (size, consecutive observations)
        self.done: set[str] = set()

    def observe(self, files: list[RemoteFile]) -> list[str]:
        stable = []
        present = {f.name for f in files}
        for f in files:
            if f.name in self.done or f.size <= 0:
                self._seen.pop(f.name, None)
                continue
            size, n = self._seen.get(f.name, (f.size, 0))
            n = n + 1 if size == f.size else 1
            self._seen[f.name] = (f.size, n)
            if n >= self.polls:
                stable.append(f.name)
        for gone in set(self._seen) - present:
            del self._seen[gone]
        return sorted(stable)

    def mark_done(self, name: str) -> None:
        self.done.add(name)
        self._seen.pop(name, None)


def local_io(folder: str | os.PathLike, pattern: str = "*") -> tuple[Lister, Fetcher]:
    root = Path(folder)

    def lister() -> list[RemoteFile]:
        if not root.is_dir():
            return []
        return [RemoteFile(p.name, p.stat().st_size) for p in root.iterdir()
                if p.is_file() and fnmatch.fnmatch(p.name, pattern)]

    def fetcher(name: str, dest: Path) -> None:
        shutil.copyfile(root / name, dest)

    return lister, fetcher


def ssh_io(host: str, folder: str, pattern: str = "*", timeout: int = 120) -> tuple[Lister, Fetcher]:
    """Linux/WSL folder on ``host`` (``find`` + ``scp``)."""
    def lister() -> list[RemoteFile]:
        cmd = f"find {folder!r} -maxdepth 1 -type f -name {pattern!r} -printf '%f\\t%s\\n'"
        r = subprocess.run(["ssh", "-o", "ConnectTimeout=20", host, cmd], capture_output=True, text=True, timeout=60)
        out = []
        for line in r.stdout.splitlines():
            n, _, s = line.rpartition("\t")
            if n and s.isdigit():
                out.append(RemoteFile(n, int(s)))
        return out

    def fetcher(name: str, dest: Path) -> None:
        subprocess.run(["scp", "-q", f"{host}:{folder.rstrip('/')}/{name}", str(dest)], check=True, timeout=timeout)

    return lister, fetcher


def io_for(farm_dir: str, pattern: str = "*") -> tuple[Lister, Fetcher]:
    """``host:/path`` -> ssh, anything else -> local folder."""
    if ":" in farm_dir and not farm_dir.startswith(("/", ".", "~")):
        host, _, folder = farm_dir.partition(":")
        return ssh_io(host, folder, pattern)
    return local_io(farm_dir, pattern)


def watch(project_dir: str | os.PathLike, item_id: str, *, lister: Lister, fetcher: Fetcher,
          pattern: str = "*", tag: str | None = None, interval: float = 60.0, timeout: float = 150 * 60.0,
          polls: int = 2, notes: str = "", sleep: Callable[[float], None] = time.sleep,
          clock: Callable[[], float] = time.monotonic, max_polls: int | None = None,
          build_fn: Callable[[Path], object] | None = None, on_publish: Callable[[str], None] | None = None) -> list[str]:
    """Publish files matching ``pattern`` into ``item_id`` as they become stable. Returns published names.

    All files of one run land in a single version (``tag``, auto-numbered on the first file when omitted).
    The page is rebuilt after each batch (``build_fn``, default ``page.build``; pass a no-op to skip).
    """
    if build_fn is None:
        from .page import build as build_fn  # local import: page pulls in the media stack
    d = Path(project_dir)
    item = load(d).item(item_id)
    have = {os.path.basename(f) for v in item.versions for f in v.files}
    tracker = StableTracker(polls)
    for n in have:
        tracker.done.add(n)
    incoming = media_dir(d) / item_id / ".incoming"
    incoming.mkdir(parents=True, exist_ok=True)
    published: list[str] = []
    start, n_polls = clock(), 0
    while True:
        n_polls += 1
        try:
            files = [f for f in lister() if fnmatch.fnmatch(f.name, pattern)]
        except Exception:  # farm hiccup: try again next poll
            files = []
        batch = []
        for name in tracker.observe(files):
            tmp = incoming / (name + ".part")
            try:
                fetcher(name, tmp)
            except Exception:
                tmp.unlink(missing_ok=True)
                continue
            final = incoming / name
            os.replace(tmp, final)
            batch.append(final)
            tracker.mark_done(name)
            published.append(name)
        if batch:
            if tag is None:
                tag = ops.add_version(d, item_id, batch, notes=notes).tag
            else:
                ops.add_version(d, item_id, batch, tag=tag, notes=notes, extend=True)
            build_fn(d)
            for f in batch:
                if on_publish:
                    on_publish(f.name)
        if (max_polls is not None and n_polls >= max_polls) or clock() - start >= timeout:
            return published
        sleep(interval)
