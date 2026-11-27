"""First-run multi-version Proteus self-adaptation and capability profiling script.

Runs a non-destructive 5-stage probe on the user's installed Proteus 8.x:
  1. Static discovery: PE version, install/data/template paths, .LIB count, DLL hashes, Keil toolchains.
  2. Offline codec check: create LED circuit, import real devices, save, reopen, check round-trip.
  3. Isolated-desktop UI discovery: launch PDS.EXE privately, refresh & dump native menus,
     detect UI language, auto-map canonical actions.
  4. Native verification: SDF netlist export, disable wire current arrows, native Save As
     (learning this version's RELEASE/FILEVER & read-back support), optional VSM run & 300-DPI bitmap export.
  5. Profile export: writes proteus-profile.json with verified capabilities and diagnostics for any
     unmapped UI items so the Agent can adapt seamlessly to any Proteus 8.x build/language.

Usage:
    & ".venv-proteus/Scripts/python.exe" -X utf8 "<skill_dir>/scripts/adapt_proteus.py" --out proteus-profile.json
"""
from __future__ import annotations

import argparse
import ctypes as ct
from ctypes import wintypes as w
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from zipfile import ZipFile

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from bootstrap import discover_keil_and_gcc  # noqa: E402


def _inspect_pdsprj_header(path: Path) -> dict:
    with ZipFile(path) as zf:
        xml_root = ET.fromstring(zf.read("PROJECT.XML"))
        ts = xml_root.find("TIMESTAMP")
        with zf.open("ROOT.CDB") as cdb:
            cdb_version, = struct.unpack("<I", cdb.read(4))
        return {
            "release": ts.get("RELEASE") if ts is not None else None,
            "filever": ts.get("FILEVER") if ts is not None else None,
            "encoding": xml_root.get("ENCODING"),
            "cdb_version": cdb_version,
            "member_count": len(zf.namelist()),
        }


def _detect_ui_language(menu_rows: list[dict]) -> str:
    joined = " ".join(row["path"] for row in menu_rows)
    if any(token in joined for token in ("文件", "工具", "调试", "系统", "图表")):
        return "zh-CN"
    if any(token in joined for token in ("File/", "Tool/", "Debug/", "System/", "Graph/")):
        return "en-US"
    return "other"


def _detect_graph_prefix(menu_rows: list[dict]) -> str | None:
    tops = []
    for row in menu_rows:
        top = row["path"].split("/", 1)[0]
        if top not in tops:
            tops.append(top)
    for top in tops:
        low = top.lower()
        if low.startswith("graph") or "图表" in top:
            return top
    return None


def _check_816_dll_gates(env) -> dict:
    """Check whether this Proteus build matches upstream 8.16 DLL fingerprints (read-only)."""
    hashes = env.dll_hashes()
    result = {"precise_time_dll_match": False, "interactive_controls_dll_match": False}
    try:
        import simulation
        import interactive_native

        sim_src = Path(simulation.__file__).read_text(encoding="utf-8", errors="ignore")
        int_src = Path(interactive_native.__file__).read_text(encoding="utf-8", errors="ignore")
        wincore = hashes.get("WINCORE.DLL")
        if wincore and wincore in sim_src:
            result["precise_time_dll_match"] = True
        isis = hashes.get("ISIS.DLL")
        netlist = hashes.get("NETLIST.DLL")
        prims = hashes.get("PRIMS.DLL")
        if isis and netlist and prims and all(h in int_src for h in (isis, netlist, prims)):
            result["interactive_controls_dll_match"] = True
    except Exception:
        pass
    return result


def _probe_animation_dialog(session, profile_menus: dict) -> dict:
    import proteus_native as native

    user = ct.WinDLL("user32", use_last_error=True)
    user.SendMessageW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    user.SendMessageW.restype = w.LPARAM

    anim_info = profile_menus.get("System/Set Animation Options")
    if not anim_info:
        return {"status": "needs_manual_mapping", "reason": "Animation Options menu not mapped"}
    session.menu("System/Set Animation Options")
    time.sleep(0.35)
    dlg = session._wait(lambda: next((r for r in native.windows(session.pid) if r["cls"] == "#32770"), None))
    checkbox = None
    for ch in dlg.get("children", []):
        if ch.get("cls") != "Button":
            continue
        title = ch.get("title", "")
        if any(k in title for k in ("箭头", "Arrow")):
            checkbox = {"title": title, "control_id": ch["control_id"]}
            if user.SendMessageW(ch["hwnd"], 0x00F0, 0, 0) == 1:
                session._click(dlg, title)
                time.sleep(0.1)
            break
    ok_btn = next(
        (ch["title"] for ch in dlg.get("children", []) if ch["cls"] == "Button" and any(k in ch["title"] for k in ("确定", "OK", "&OK"))),
        None,
    )
    if ok_btn:
        session._click(dlg, ok_btn)
        time.sleep(0.25)
    return {
        "status": "verified" if checkbox else "needs_manual_mapping",
        "dialog_title": dlg["title"],
        "arrow_checkbox": checkbox,
    }


def _probe_export_bitmap(session, out_bmp: Path) -> dict:
    import proteus_native as native

    user = ct.WinDLL("user32", use_last_error=True)
    user.SendMessageW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    user.SendMessageW.restype = w.LPARAM

    session.menu("File/Export Graphics/Export Bitmap")
    dlg = session._wait(lambda: next((r for r in native.windows(session.pid) if r["cls"] == "#32770"), None))
    dlg_title = dlg["title"]
    controls = {}
    for label, cid in (("dpi_300", 1026), ("color_256", 1538), ("output_file", 3584), ("select_file_btn", 157)):
        ch = next((x for x in dlg["children"] if x["control_id"] == cid), None)
        if ch:
            controls[label] = {"control_id": cid, "title": ch["title"], "cls": ch["cls"]}
    if len(controls) < 4:
        # Close dialog cleanly and return children for Agent adaptation
        cancel = next((x["title"] for x in dlg["children"] if x["cls"] == "Button" and any(k in x["title"] for k in ("Cancel", "取消"))), None)
        if cancel:
            session._click(dlg, cancel)
        return {
            "status": "needs_manual_mapping",
            "dialog_title": dlg_title,
            "matched_controls": controls,
            "all_children": [{"cls": x["cls"], "control_id": x["control_id"], "title": x["title"]} for x in dlg["children"]],
        }

    for cid in (1026, 1538, 3584):
        ch = next(x for x in dlg["children"] if x["control_id"] == cid)
        if user.SendMessageW(ch["hwnd"], 0x00F0, 0, 0) != 1:
            session._click(dlg, ch["title"])
    select = next(x for x in dlg["children"] if x["control_id"] == 157)
    session._click(dlg, select["title"])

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
    return {
        "status": "verified",
        "dialog_title": dlg_title,
        "chooser_title": chooser["title"],
        "controls": controls,
        "bmp_bytes": out_bmp.stat().st_size,
    }


def run_adaptation(
    install: str | None = None,
    data: str | None = None,
    offline_only: bool = False,
    skip_vsm: bool = False,
    isolated: bool = True,
) -> dict:
    from proteus_compat import (
        AdaptiveSession,
        AdaptiveSimulation,
        Environment,
        IsolatedDesktop,
        ProjectAdapter,
        discover_canonical_menus,
    )

    env = Environment.discover(install=install, data=data)
    adapter = ProjectAdapter(env)
    dll_gates = _check_816_dll_gates(env)
    keil = discover_keil_and_gcc()

    profile: dict = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "environment": env.report(),
        "keil_toolchains": keil,
        "ui_language": "unknown",
        "graph_menu_prefix": None,
        "template_format": _inspect_pdsprj_header(env.template),
        "native_format": {},
        "menus": {},
        "dialogs": {},
        "buttons": {},
        "export_bitmap": {},
        "capabilities": {
            "offline_create_edit": {"status": "not_run"},
            "device_import": {"status": "not_run"},
            "native_menu_discovery": {"status": "not_run"},
            "native_netlist": {"status": "not_run"},
            "disable_current_arrows": {"status": "not_run"},
            "native_save_as": {"status": "not_run"},
            "native_saved_reopen": {"status": "not_run"},
            "isolated_vsm_run": {"status": "not_run"},
            "color_bitmap_export": {"status": "not_run"},
            "precise_timer_run_for": {
                "status": "verified_dll_match" if dll_gates["precise_time_dll_match"] else "unsupported",
                "reason": "Matches verified 8.16 WINCORE.DLL fingerprint"
                if dll_gates["precise_time_dll_match"]
                else "WINCORE.DLL fingerprint differs from 8.16 baseline; use menu-based start/pause/stop.",
            },
            "memory_interactive_controls": {
                "status": "verified_dll_match" if dll_gates["interactive_controls_dll_match"] else "unsupported",
                "reason": "Matches verified 8.16 ISIS/NETLIST/PRIMS fingerprints"
                if dll_gates["interactive_controls_dll_match"]
                else "DLL fingerprints differ from 8.16 baseline; actuator memory layout is not verified.",
            },
        },
        "adaptation_diagnostics": {},
    }

    work = Path(tempfile.mkdtemp(prefix="proteus-adapt-"))
    try:
        # Stage 2: Offline create + real device import + save + open roundtrip
        draft = work / "adapt_led_draft.pdsprj"
        try:
            circuit = adapter.create()
            circuit.import_device("LED-RED", "ACTIVE").import_device("VSOURCE", "ASIMMDLS")
            profile["capabilities"]["device_import"] = {"status": "verified", "tested": ["LED-RED@ACTIVE", "VSOURCE@ASIMMDLS"]}
            circuit.add("VSOURCE", "V1", "5V", 0, 0)
            circuit.add("RESISTOR", "R1", "330", 2540000, 2540000)
            circuit.add("LED-RED", "D1", "LED-RED", 5080000, 0)
            circuit.connect("V1.+", "R1.1").connect("R1.2", "D1.A").connect("D1.K", "V1.-")
            circuit.add_terminal("ground", "", "V1.-", position=(508000, -2540000), rotation=0)
            circuit.save(draft)
            reopened = adapter.open(draft)
            if reopened.nets() != circuit.nets() or reopened.pins("D1") != circuit.pins("D1"):
                raise RuntimeError("Offline save/reopen net or pin mismatch")
            profile["capabilities"]["offline_create_edit"] = {"status": "verified"}
        except Exception as err:
            profile["capabilities"]["offline_create_edit"] = {"status": "failed", "reason": str(err)}
            return profile

        if offline_only:
            return profile

        # Stage 3 & 4: Single isolated-desktop native session to learn menus, dialogs, native format, VSM, bitmap
        native_saved = work / "adapt_led_native.pdsprj"
        sdf_path = work / "adapt_led.sdf"
        bmp_path = work / "adapt_live.bmp"
        session = None

        with IsolatedDesktop(enabled=isolated, prefix="ProteusAdapt") as desk:
            try:
                session = AdaptiveSession(draft, env.executable, profile=profile)
                desk.restore_popen()

                # Stage 3: Full menu discovery
                all_menus = session.menu_items()
                profile["ui_language"] = _detect_ui_language(all_menus)
                profile["graph_menu_prefix"] = _detect_graph_prefix(all_menus)
                discovered, unmatched = discover_canonical_menus(all_menus)
                profile["menus"] = discovered
                session.profile = profile
                if unmatched:
                    profile["capabilities"]["native_menu_discovery"] = {
                        "status": "needs_manual_mapping",
                        "unmatched": unmatched,
                    }
                    profile["adaptation_diagnostics"]["all_menus"] = all_menus
                else:
                    profile["capabilities"]["native_menu_discovery"] = {
                        "status": "verified",
                        "mapped_count": len(discovered),
                    }

                # Stage 4a: Disable wire current arrows
                try:
                    anim_res = _probe_animation_dialog(session, discovered)
                    profile["capabilities"]["disable_current_arrows"] = anim_res
                    if anim_res.get("dialog_title"):
                        profile["dialogs"]["Animation Options"] = anim_res["dialog_title"]
                except Exception as err:
                    profile["capabilities"]["disable_current_arrows"] = {"status": "failed", "reason": str(err)}

                # Stage 4b: Native SDF netlist export
                try:
                    netlist = session.export_netlist(sdf_path)
                    expected_parts = {"V1", "R1", "D1"}
                    if not expected_parts <= set(netlist["parts"]):
                        raise RuntimeError(f"Expected parts {expected_parts}, got {list(netlist['parts'])}")
                    profile["capabilities"]["native_netlist"] = {
                        "status": "verified",
                        "parts": len(netlist["parts"]),
                        "nets": len(netlist["nets"]),
                    }
                except Exception as err:
                    profile["capabilities"]["native_netlist"] = {"status": "failed", "reason": str(err)}

                # Stage 4c: Native Save As -> learn this Proteus version's native RELEASE/FILEVER
                try:
                    session.save_as(native_saved)
                    native_hdr = _inspect_pdsprj_header(native_saved)
                    profile["native_format"] = native_hdr
                    profile["capabilities"]["native_save_as"] = {
                        "status": "verified",
                        "release": native_hdr["release"],
                        "filever": native_hdr["filever"],
                    }
                except Exception as err:
                    profile["capabilities"]["native_save_as"] = {"status": "failed", "reason": str(err)}

                # Stage 4d: Optional VSM run + 300-DPI color bitmap export
                if not skip_vsm and "Debug/Run Simulation" in discovered:
                    try:
                        sim = AdaptiveSimulation(session)
                        session.menu("Debug/Run Simulation")
                        time.sleep(2.5)
                        snap = sim.status()
                        if snap.get("state") != "running":
                            raise RuntimeError(f"VSM state after 2.5s: {snap}")
                        profile["capabilities"]["isolated_vsm_run"] = {
                            "status": "verified",
                            "state": snap["state"],
                            "isolated_desktop": isolated,
                        }
                        sim.pause()
                        time.sleep(0.35)
                        if "File/Export Graphics/Export Bitmap" in discovered:
                            bmp_res = _probe_export_bitmap(session, bmp_path)
                            profile["export_bitmap"] = bmp_res
                            profile["capabilities"]["color_bitmap_export"] = {
                                "status": bmp_res["status"],
                                "bmp_bytes": bmp_res.get("bmp_bytes"),
                            }
                            if bmp_res.get("dialog_title"):
                                profile["dialogs"]["Export Bitmap"] = bmp_res["dialog_title"]
                        sim.stop()
                    except Exception as err:
                        profile["capabilities"]["isolated_vsm_run"] = {"status": "failed", "reason": str(err)}

                session.close()
                session = None
            finally:
                if session is not None and session.process.poll() is None:
                    session.process.terminate()
                    session.process.wait(timeout=5)

        # Stage 4e: Verify whether native-saved .pdsprj can be read & reopened offline
        if native_saved.is_file():
            try:
                adapter.read(native_saved)
                adapter.open(native_saved)
                profile["capabilities"]["native_saved_reopen"] = {"status": "verified"}
            except Exception as err:
                profile["capabilities"]["native_saved_reopen"] = {
                    "status": "limited",
                    "reason": str(err),
                    "hint": "Offline read/open rejected this version's native-saved file; edit draft before native Save As.",
                }
    finally:
        shutil.rmtree(work, ignore_errors=True)

    return profile


def main() -> int:
    parser = argparse.ArgumentParser(description="Auto-adapt proteus-agent-skill to this machine's Proteus version.")
    parser.add_argument("--install", help="Explicit Proteus installation directory (containing BIN/PDS.EXE)")
    parser.add_argument("--data", help="Explicit Proteus DATA directory (containing LIBRARY and SAMPLES)")
    parser.add_argument("--out", type=Path, default=Path("proteus-profile.json"), help="Output profile JSON path")
    parser.add_argument("--save-global", action="store_true", help="Also write profile to ~/.proteus-agent/proteus-profile.json")
    parser.add_argument("--offline-only", action="store_true", help="Skip launching Proteus GUI (static + offline codec only)")
    parser.add_argument("--skip-vsm", action="store_true", help="Skip VSM run and bitmap export check")
    parser.add_argument("--visible", action="store_true", help="Run on interactive desktop instead of isolated desktop")
    args = parser.parse_args()

    try:
        profile = run_adaptation(
            install=args.install,
            data=args.data,
            offline_only=args.offline_only,
            skip_vsm=args.skip_vsm,
            isolated=not args.visible,
        )
        out_path = args.out.resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(profile, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        if args.save_global:
            from proteus_compat import GLOBAL_PROFILE_PATH

            GLOBAL_PROFILE_PATH.parent.mkdir(parents=True, exist_ok=True)
            GLOBAL_PROFILE_PATH.write_text(json.dumps(profile, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        summary = {
            "status": "ok",
            "profile_path": str(out_path),
            "version": profile["environment"].get("version"),
            "ui_language": profile["ui_language"],
            "native_format": profile["native_format"],
            "capabilities": {k: v.get("status") for k, v in profile["capabilities"].items()},
            "needs_agent_attention": [
                k for k, v in profile["capabilities"].items()
                if v.get("status") in ("failed", "needs_manual_mapping")
            ],
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    except Exception as error:
        print(json.dumps({"status": "error", "error": str(error)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
