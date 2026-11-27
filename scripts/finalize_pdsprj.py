"""All-in-one version-adaptive Proteus project finalizer:
  GBK 2D annotations + disable wire current arrows + native SDF export
  + native Save As + optional live VSM run & 300-DPI 256-color screenshot
in a SINGLE Proteus GUI launch (isolated desktop by default).

Reads proteus-profile.json automatically so menu paths, dialog titles, and native
RELEASE/FILEVER validation adapt to the user's installed Proteus 8.x version.

Usage:
    python finalize_pdsprj.py --in draft.pdsprj --out final.pdsprj \
        --annotations labels.json --sdf out.sdf --run-seconds 6 --capture-png run.png
"""
from __future__ import annotations

import argparse
import ctypes as ct
from ctypes import wintypes as w
import json
import re
import shutil
import struct
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

# Verified Proteus 8.x native 2D GBK text style (exact 96 bytes, Default Font at [60:73], height 3.8mm)
_STYLE96_BASE = bytearray.fromhex(
    "04022200000000c09e00008000000000c8c8aa00c8c8aa00027f434f4d504f4e"
    "454e54000000000000000000000000000400000060cc0500c019030044656661"
    "756c7420466f6e74000000000000000000000000000000000000000000000000"
)
assert len(_STYLE96_BASE) == 96 and bytes(_STYLE96_BASE[60:73]) == b"Default Font\x00"
STYLE96 = bytes(_STYLE96_BASE)
SECTION = b"ISIS CIRCUIT FILE\x1a\0"
ALIGN_MAP = {"left": 0x00, "center": 0x04, "right": 0x05}
FIRMWARE_EXTS = {".hex", ".cof", ".elf", ".bin", ".s19"}


def make_style96(align: str = "center") -> bytes:
    """Return verified 96-byte style with alignment byte [48] set (center=0x04, left=0x00, right=0x05)."""
    buf = bytearray(_STYLE96_BASE)
    buf[48] = ALIGN_MAP.get(align, 0x04)
    return bytes(buf)


def inject_gbk_texts(
    pdsprj_path: Path,
    texts: list[tuple[int, int, str] | tuple[int, int, str, str]],
    out_path: Path,
) -> Path:
    """Append native 0x20 2D GBK text records into ROOT.DSN OBJECT DATA cleanly."""
    with ZipFile(pdsprj_path, "r") as zin:
        items = {name: zin.read(name) for name in zin.namelist()}

    dsn = items["ROOT.DSN"]
    matches = [m.start() for m in re.finditer(re.escape(SECTION), dsn)]
    if len(matches) < 2:
        raise RuntimeError("Expected root and default sheet sections in ROOT.DSN")
    root_sec, default_sec = matches[0], matches[1]

    insert_at = default_sec - 1
    if dsn[insert_at] != 0xFF:
        raise RuntimeError(f"Expected 0xFF end sentinel at {insert_at}, got {dsn[insert_at]:#x}")

    chunks = []
    for item in texts:
        if len(item) == 4:
            x, y, text, align = item
        else:
            x, y, text = item
            align = "center"
        payload = make_style96(align) + text.encode("gbk") + b"\0"
        rec = struct.pack("<BiiIII", 0x20, int(x), int(y), 0, len(payload) + 8, len(payload)) + payload
        chunks.append(rec)
    added = b"".join(chunks)
    delta = len(added)

    old_dir, = struct.unpack_from("<I", dsn, root_sec - 4)
    new_dir = old_dir + delta
    new_default = default_sec + delta

    suffix = bytearray(dsn[insert_at:])
    sheet_dir = old_dir - default_sec + 1
    if suffix[sheet_dir : sheet_dir + 2] != b"\x02\x00":
        raise RuntimeError(f"Unexpected sheet directory header at {sheet_dir}")
    cursor = sheet_dir + 2
    for old_off, new_off in ((root_sec, root_sec), (default_sec, new_default)):
        size = suffix[cursor + 4]
        ptr = cursor + 5 + size + 2
        got, = struct.unpack_from("<I", suffix, ptr)
        if got != old_off:
            raise RuntimeError(f"Sheet directory pointer mismatch: {got} != {old_off}")
        struct.pack_into("<I", suffix, ptr, new_off)
        cursor = ptr + 4

    new_dsn = bytearray()
    new_dsn.extend(dsn[: root_sec - 4])
    new_dsn.extend(struct.pack("<I", new_dir))
    new_dsn.extend(dsn[root_sec:insert_at])
    new_dsn.extend(added)
    new_dsn.extend(suffix)
    items["ROOT.DSN"] = bytes(new_dsn)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(out_path, "w", compression=ZIP_DEFLATED) as zout:
        for name, data in items.items():
            zout.writestr(name, data)
    return out_path


def disable_current_arrows(session) -> bool:
    """Uncheck 'Show Wire Current with Arrows' so I2C/digital buses are not split by WPROBE."""
    import proteus_native as native

    user = ct.WinDLL("user32", use_last_error=True)
    user.SendMessageW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    user.SendMessageW.restype = w.LPARAM

    try:
        session.menu("System/Set Animation Options")
    except ValueError:
        items = session.menu_items()
        anim_item = next(
            (it["path"] for it in items if "动画选项" in it["path"] or "Animation Options" in it["path"]),
            None,
        )
        if not anim_item:
            return False
        session.menu(anim_item)

    time.sleep(0.35)
    dlg = session._wait(
        lambda: next((r for r in native.windows(session.pid) if r["cls"] == "#32770"), None)
    )
    changed = False
    for ch in dlg.get("children", []):
        if ch.get("cls") != "Button":
            continue
        title = ch.get("title", "")
        if any(k in title for k in ("箭头", "Arrow")):
            if user.SendMessageW(ch["hwnd"], 0x00F0, 0, 0) == 1:
                session._click(dlg, title)
                time.sleep(0.1)
                changed = True
    ok_btn = next(
        (ch["title"] for ch in dlg.get("children", []) if ch["cls"] == "Button" and any(k in ch["title"] for k in ("确定", "OK", "&OK"))),
        None,
    )
    if ok_btn:
        session._click(dlg, ok_btn)
        time.sleep(0.25)
    return changed


def export_color_bitmap(session, out_bmp: Path) -> Path:
    """Export current schematic canvas (works while paused in VSM) at 300 DPI + 256-color."""
    import proteus_native as native

    user = ct.WinDLL("user32", use_last_error=True)
    user.SendMessageW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    user.SendMessageW.restype = w.LPARAM

    out_bmp = out_bmp.resolve()
    out_bmp.parent.mkdir(parents=True, exist_ok=True)
    if out_bmp.exists():
        out_bmp.unlink()

    try:
        session.menu("File/Export Graphics/Export Bitmap")
    except ValueError:
        menu_path = next(
            (it["path"] for it in session.menu_items() if "导出位图" in it["path"] or "Export Bitmap" in it["path"]),
            None,
        )
        if not menu_path:
            raise RuntimeError("Could not locate Export Bitmap menu; run adapt_proteus.py to map it.")
        session.menu(menu_path)

    dialog = session._find_dialog_any(session._dialog_titles("Export Bitmap"))
    dlg_title = dialog["title"]

    # Read learned control IDs from profile if customized, otherwise use verified Proteus 8.x IDs
    prof_bmp = (session.profile or {}).get("export_bitmap", {}).get("controls", {})
    dpi_id = (prof_bmp.get("dpi_300") or {}).get("control_id", 1026)
    color_id = (prof_bmp.get("color_256") or {}).get("control_id", 1538)
    outfile_id = (prof_bmp.get("output_file") or {}).get("control_id", 3584)
    select_id = (prof_bmp.get("select_file_btn") or {}).get("control_id", 157)

    for target_id in (dpi_id, color_id, outfile_id):
        ch = next((x for x in dialog["children"] if x["control_id"] == target_id), None)
        if ch and user.SendMessageW(ch["hwnd"], 0x00F0, 0, 0) != 1:
            session._click(dialog, ch["title"])

    select = next(x for x in dialog["children"] if x["control_id"] == select_id)
    session._click(dialog, select["title"])

    def find_chooser():
        return next(
            (
                r for r in native.windows(session.pid)
                if r["cls"] == "#32770"
                and r["title"] != dlg_title
                and any(x["control_id"] == 1148 and x["cls"] == "Edit" for x in r["children"])
            ),
            None,
        )

    chooser = session._wait(find_chooser)
    session._fill_file_dialog(chooser, out_bmp)
    session._click(session._find_dialog_any((dlg_title,)), "&OK")
    session._wait(lambda: out_bmp.is_file() and out_bmp.stat().st_size > 10000)
    return out_bmp


def bmp_to_png(bmp_path: Path, png_path: Path) -> Path:
    """Convert BMP to PNG via built-in Windows .NET System.Drawing (no Pillow required)."""
    png_path = png_path.resolve()
    png_path.parent.mkdir(parents=True, exist_ok=True)
    ps = (
        "Add-Type -AssemblyName System.Drawing; "
        f"$img = [System.Drawing.Image]::FromFile('{bmp_path.resolve()}'); "
        f"$img.Save('{png_path}', [System.Drawing.Imaging.ImageFormat]::Png); "
        "$img.Dispose();"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
    return png_path


def copy_sibling_firmware(src_dir: Path, dst_dir: Path) -> list[str]:
    copied = []
    if not src_dir.is_dir():
        return copied
    for p in src_dir.iterdir():
        if p.is_file() and p.suffix.lower() in FIRMWARE_EXTS:
            shutil.copy2(p, dst_dir / p.name)
            copied.append(p.name)
    return copied


def finalize_project(
    in_pdsprj: Path,
    out_pdsprj: Path,
    annotations: list[tuple[int, int, str] | tuple[int, int, str, str]] | None = None,
    sdf_out: Path | None = None,
    run_seconds: float = 0.0,
    capture_png: Path | None = None,
    firmware_dir: Path | None = None,
    isolated: bool = True,
    profile_path: Path | None = None,
    frameless: bool = False,
    canvas_in: tuple[float, float] | None = None,
) -> dict:
    """Single-session adaptive finalizer: optional frameless canvas -> annotate -> disable arrows -> SDF -> native save_as -> optional VSM."""
    from proteus_compat import (
        AdaptiveSession,
        AdaptiveSimulation,
        Environment,
        IsolatedDesktop,
        load_profile,
        make_frameless_wide_canvas,
    )

    profile = load_profile(profile_path)
    env = Environment.discover(profile=profile)
    work = Path(tempfile.mkdtemp(prefix="proteus-final-"))
    summary: dict = {"out": str(out_pdsprj.resolve()), "proteus_version": env.version}
    bmp_tmp = work / "live_color.bmp"
    try:
        stage_src = in_pdsprj
        if frameless or canvas_in is not None:
            w_in, h_in = canvas_in or (22.0, 14.0)
            stage_src = work / "frameless.pdsprj"
            make_frameless_wide_canvas(in_pdsprj, width_in=w_in, height_in=h_in, out_path=stage_src)
            summary["frameless_canvas_in"] = [w_in, h_in]

        work_in = work / "stage.pdsprj"
        if annotations:
            inject_gbk_texts(stage_src, annotations, work_in)
            summary["annotations"] = len(annotations)
        else:
            shutil.copy2(stage_src, work_in)
            summary["annotations"] = 0

        fw_src = firmware_dir or out_pdsprj.parent
        copied_fw = copy_sibling_firmware(fw_src, work)
        if not copied_fw and in_pdsprj.parent != fw_src:
            copied_fw = copy_sibling_firmware(in_pdsprj.parent, work)
        if copied_fw:
            summary["firmware_copied"] = copied_fw

        out_pdsprj.parent.mkdir(parents=True, exist_ok=True)
        if out_pdsprj.exists():
            out_pdsprj.unlink()

        session = None
        with IsolatedDesktop(enabled=isolated, prefix="ProteusFinal") as desk:
            try:
                session = AdaptiveSession(work_in, env.executable, profile=profile)
                desk.restore_popen()

                arrows_changed = disable_current_arrows(session)
                summary["arrows_disabled"] = True
                summary["arrows_changed"] = arrows_changed

                sdf_target = sdf_out or (work / "verify.sdf")
                if sdf_target.exists():
                    sdf_target.unlink()
                netlist = session.export_netlist(sdf_target)
                summary["parts"] = len(netlist["parts"])
                summary["nets"] = len(netlist["nets"])

                session.save_as(out_pdsprj)

                if run_seconds > 0 or capture_png is not None:
                    sim = AdaptiveSimulation(session)
                    session.menu("Debug/Run Simulation")
                    wait_s = run_seconds if run_seconds > 0 else 6.0
                    time.sleep(wait_s)
                    snap = sim.status()
                    summary["vsm_state"] = snap.get("state")
                    if snap.get("state") != "running":
                        raise RuntimeError(f"VSM did not stay running after {wait_s}s: {snap}")
                    if capture_png is not None:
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

        if capture_png is not None and bmp_tmp.is_file():
            bmp_to_png(bmp_tmp, capture_png)
            summary["png"] = str(capture_png.resolve())
            summary["png_bytes"] = capture_png.stat().st_size

        with ZipFile(out_pdsprj) as zf:
            ver = ET.fromstring(zf.read("PROJECT.XML")).find("TIMESTAMP")
            summary["release"] = ver.get("RELEASE") if ver is not None else None
            summary["filever"] = ver.get("FILEVER") if ver is not None else None
            expected = (profile or {}).get("native_format") or {}
            exp_rel, exp_fv = expected.get("release"), expected.get("filever")
            if exp_rel and summary["release"] != exp_rel:
                raise RuntimeError(f"Native RELEASE mismatch: got {summary['release']}, profile expected {exp_rel}")
            if exp_fv and summary["filever"] != exp_fv:
                raise RuntimeError(f"Native FILEVER mismatch: got {summary['filever']}, profile expected {exp_fv}")
    finally:
        shutil.rmtree(work, ignore_errors=True)

    return summary


def _load_annotations(path: Path) -> list[tuple[int, int, str, str]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    out = []
    for item in raw:
        if isinstance(item, dict):
            out.append((int(item["x"]), int(item["y"]), str(item["text"]), str(item.get("align", "center"))))
        else:
            x, y, text = item[:3]
            align = item[3] if len(item) > 3 else "center"
            out.append((int(x), int(y), str(text), str(align)))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Single-session adaptive Proteus project finalizer & VSM verifier.")
    parser.add_argument("--in", dest="in_file", type=Path, required=True, help="Input draft .pdsprj")
    parser.add_argument("--out", dest="out_file", type=Path, required=True, help="Final native .pdsprj")
    parser.add_argument("--annotations", type=Path, help="Optional JSON file of GBK 2D annotations")
    parser.add_argument("--sdf", type=Path, help="Optional path to keep exported native SDF")
    parser.add_argument("--firmware-dir", type=Path, help="Directory containing .hex/.cof firmware (default: --out parent)")
    parser.add_argument("--run-seconds", type=float, default=0.0, help="If >0, run VSM for N seconds in same session")
    parser.add_argument("--capture-png", type=Path, help="If set, pause VSM and export 300-DPI 256-color PNG")
    parser.add_argument("--profile", type=Path, help="Optional proteus-profile.json path")
    parser.add_argument("--frameless", action="store_true", help="Strip __DEFAULT__ frame and expand canvas")
    parser.add_argument("--canvas-in", type=str, help="Canvas size in inches as WxH (e.g. 22x14); implies --frameless")
    parser.add_argument("--visible", action="store_true", help="Run on interactive desktop instead of isolated desktop")
    args = parser.parse_args()

    canvas_in = None
    if args.canvas_in:
        w_str, h_str = args.canvas_in.lower().split("x", 1)
        canvas_in = (float(w_str), float(h_str))

    ann = _load_annotations(args.annotations) if args.annotations else None
    summary = finalize_project(
        in_pdsprj=args.in_file,
        out_pdsprj=args.out_file,
        annotations=ann,
        sdf_out=args.sdf,
        run_seconds=args.run_seconds,
        capture_png=args.capture_png,
        firmware_dir=args.firmware_dir,
        isolated=not args.visible,
        profile_path=args.profile,
        frameless=args.frameless,
        canvas_in=canvas_in,
    )
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
