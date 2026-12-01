# SPDX-License-Identifier: AGPL-3.0-or-later
"""Print this machine's worker heartbeat (GPU stats, capabilities, yield flag) as JSON.

Install diagnostics: `spectracut-worker-probe` (or `python -m spectracut_host.worker.probe`)
shows what the scheduler will see.
"""

from __future__ import annotations

import json

from spectracut.render.probe import probe


def main() -> None:
    print(json.dumps(probe(), indent=2))


if __name__ == "__main__":
    main()
