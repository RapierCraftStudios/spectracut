"""``spectracut-engine <module> ...``: thin dispatcher; each module registers its own subcommands."""
from __future__ import annotations

import argparse
import importlib
import sys

MODULES = ["device", "capture", "review", "rhythm", "plate", "kinetic", "sfx"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="spectracut-engine")
    sub = ap.add_subparsers(dest="module", required=True)
    for name in MODULES:
        try:
            mod = importlib.import_module(f"spectracut_engine.{name}.cli")
        except ModuleNotFoundError:
            continue
        mod.register(sub)
    ns = ap.parse_args(argv)
    return int(ns.func(ns) or 0)


if __name__ == "__main__":
    sys.exit(main())
