"""Run an existing Proteus .pdsprj on an isolated Windows desktop, verify VSM stays running,
and optionally export a live 300-DPI 256-color screenshot as PNG.

Usage:
    python vsm_capture.py --project MyProj/MyProj.pdsprj --seconds 6 --out run.png
"""
from __future__ import annotations

import argparse
import json
import shutil
import tempfile
import time
from pathlib import Path

from finalize_pdsprj import (
    bmp_to_png,
    copy_sibling_firmware,
    export_color_bitmap,
)


def run_and_capture(
    project: Path,
    seconds: float = 6.0,
    out_png: Path | None = None,
    isolated: bool = True,
    profile_path: Path | None = None,
) -> dict:
    from proteus_compat import (
        AdaptiveSession,
        AdaptiveSimulation,
        Environment,
        IsolatedDesktop,
        load_profile,
    )

    profile = load_profile(profile_path)
    env = Environment.discover(profile=profile)
    work = Path(tempfile.mkdtemp(prefix="proteus-vsm-"))
    work_prj = work / project.name
    shutil.copy2(project, work_prj)
    copied_fw = copy_sibling_firmware(project.parent, work)
    bmp_tmp = work / "live_color.bmp"
    summary: dict = {
        "project": str(project.resolve()),
        "proteus_version": env.version,
        "firmware_copied": copied_fw,
    }

    session = None
    try:
        with IsolatedDesktop(enabled=isolated, prefix="ProteusVSM") as desk:
            try:
                session = AdaptiveSession(work_prj, env.executable, profile=profile)
                desk.restore_popen()
                sim = AdaptiveSimulation(session)
                session.menu("Debug/Run Simulation")
                time.sleep(seconds)
                snap = sim.status()
                summary["vsm_state"] = snap.get("state")
                if snap.get("state") != "running":
                    raise RuntimeError(f"VSM stopped or blocked after {seconds}s: {snap}")
                if out_png is not None:
                    sim.pause()
                    time.sleep(0.4)
                    export_color_bitmap(session, bmp_tmp)
                    summary["bmp_bytes"] = bmp_tmp.stat().st_size
                sim.stop()
                session.close()
                session = None
            finally:
                if session is not None and session.process.poll() is None:
                    session.process.terminate()
                    session.process.wait(timeout=5)

        if out_png is not None and bmp_tmp.is_file():
            bmp_to_png(bmp_tmp, out_png)
            summary["png"] = str(out_png.resolve())
            summary["png_bytes"] = out_png.stat().st_size
    finally:
        shutil.rmtree(work, ignore_errors=True)

    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Isolated Proteus VSM runner and 300-DPI color screenshotter.")
    parser.add_argument("--project", type=Path, required=True, help="Target .pdsprj file")
    parser.add_argument("--seconds", type=float, default=6.0, help="Wall-clock seconds to run simulation (default: 6)")
    parser.add_argument("--out", type=Path, help="Optional output PNG path for live paused screenshot")
    parser.add_argument("--profile", type=Path, help="Optional proteus-profile.json path")
    parser.add_argument("--visible", action="store_true", help="Run on interactive desktop instead of isolated desktop")
    args = parser.parse_args()

    summary = run_and_capture(
        project=args.project,
        seconds=args.seconds,
        out_png=args.out,
        isolated=not args.visible,
        profile_path=args.profile,
    )
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
