"""Run the Larkspur demo end to end: serve demo_app on Legion (localhost inside WSL, nice 19), capture, curate.

    cd engine && uv run python examples/capture/run_demo.py

Output (gitignored): examples/capture/out/{manifest.json,curated.json,contact_sheet.png,shots/}
"""
from __future__ import annotations

import io
import subprocess
import tarfile
from pathlib import Path

from spectracut_engine.capture import CaptureJob, Usage, curate, run
from spectracut_engine.capture.curate import summary
from spectracut_engine.capture.remote import _wsl
from spectracut_engine.farm import FarmConfig

HERE = Path(__file__).parent
PORT = 8731
REMOTE = "~/engine-jobs/larkspur-demo-app"


def main() -> None:
    cfg = FarmConfig.load()
    job = CaptureJob.model_validate_json((HERE / "demo_job.json").read_text())
    # ship the app as a tar (files, not stdin scripts)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        tf.add(HERE / "demo_app", arcname="app")
        tf.add(HERE / "serve.sh", arcname="serve.sh")
    subprocess.run(_wsl(cfg, f"rm -rf {REMOTE}; mkdir -p {REMOTE}; tar x -C {REMOTE}"), input=buf.getvalue(), check=True)
    # nice-19 static server bound to localhost inside WSL; always torn down
    subprocess.run(_wsl(cfg, f"bash {REMOTE}/serve.sh start {PORT}"), check=True)
    try:
        ss = run(job, cfg, HERE / "out")
    finally:
        subprocess.run(_wsl(cfg, f"bash {REMOTE}/serve.sh stop"), check=False)
    res = curate(ss, [Usage(name="hero_still", display_width=900, device="laptop"),
                      Usage(name="phone_in_film", display_width=300, device="phone")],
                 sheet_path=HERE / "out" / "contact_sheet.png", manifest_path=HERE / "out" / "curated.json")
    print(summary(res))
    print("contact sheet:", res.sheet)


if __name__ == "__main__":
    main()
