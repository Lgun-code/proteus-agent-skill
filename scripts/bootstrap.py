"""First-run environment bootstrapper for proteus-agent-skill (Windows, Python 3.10+).

Pure standard library: prepares an isolated virtual environment with the bundled
proteus-automatic-api + proteus_compat runtime, discovers all installed Proteus 8.x
versions and Keil/ARM toolchains, and checks whether proteus-profile.json is ready.

Usage:
    py -3.12 "<skill_dir>/scripts/bootstrap.py"
    py -3.12 "<skill_dir>/scripts/bootstrap.py" --venv .venv-proteus
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import venv

SKILL_ROOT = Path(__file__).resolve().parent.parent
RUNTIME_DIR = SKILL_ROOT / "runtime"
RUNTIME_API_DIR = RUNTIME_DIR / "api"


def discover_keil_and_gcc() -> dict:
    """Locate Keil MDK/C51 and arm-none-eabi-gcc without hardcoding private paths."""
    uv4_hits: list[str] = []
    c51_hits: list[str] = []
    armcc_hits: list[str] = []
    armclang_hits: list[str] = []

    candidates: list[Path] = []
    for env_key in ("KEIL_ROOT", "UV4_PATH"):
        val = os.environ.get(env_key)
        if val:
            p = Path(val)
            candidates.append(p.parent.parent if p.name.lower() == "uv4.exe" else p)

    # Check Windows Registry for Keil uVision
    try:
        import winreg

        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
                for subkey in (r"SOFTWARE\Keil\Products\MDK", r"SOFTWARE\Keil\Products\C51"):
                    try:
                        with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ | view) as key:
                            path_val = winreg.QueryValueEx(key, "Path")[0]
                            if path_val:
                                p = Path(str(path_val))
                                candidates.append(p.parent if p.name.upper() in ("ARM", "C51") else p)
                    except OSError:
                        continue
    except ImportError:
        pass

    for drive in ("C:", "D:", "E:", "F:"):
        for rel in ("Keil_v5", "Keil", "Program Files\\Keil_v5", "Program Files (x86)\\Keil_v5"):
            candidates.append(Path(drive + "\\") / rel)
        root = Path(drive + "\\")
        if root.is_dir():
            try:
                for child in root.iterdir():
                    if not child.is_dir():
                        continue
                    low = child.name.lower()
                    if "keil" in low:
                        candidates.append(child)
                    elif low in ("software", "tools", "eda", "devtools", "apps"):
                        try:
                            for sub in child.iterdir():
                                if sub.is_dir() and "keil" in sub.name.lower():
                                    candidates.append(sub)
                        except OSError:
                            continue
            except OSError:
                continue

    seen: set[Path] = set()
    for base in candidates:
        try:
            root = base.resolve()
        except OSError:
            continue
        if root in seen or not root.is_dir():
            continue
        seen.add(root)
        uv4 = root / "UV4" / "UV4.exe"
        if uv4.is_file():
            uv4_hits.append(str(uv4))
        c51 = root / "C51" / "BIN" / "C51.exe"
        if c51.is_file():
            c51_hits.append(str(c51))
        armcc = root / "ARM" / "ARMCC" / "bin" / "armcc.exe"
        if armcc.is_file():
            armcc_hits.append(str(armcc))
        armclang = root / "ARM" / "ARMCLANG" / "bin" / "armclang.exe"
        if armclang.is_file():
            armclang_hits.append(str(armclang))

    gcc = shutil.which("arm-none-eabi-gcc")
    return {
        "uv4": uv4_hits,
        "c51": c51_hits,
        "armcc": armcc_hits,
        "armclang": armclang_hits,
        "arm_none_eabi_gcc": gcc,
    }


def _venv_python(venv_dir: Path) -> Path:
    return venv_dir / "Scripts" / "python.exe"


def _site_packages(venv_dir: Path) -> Path:
    return venv_dir / "Lib" / "site-packages"


def ensure_venv_and_runtime(venv_dir: Path, force_reinstall: bool = False) -> dict:
    venv_dir = venv_dir.resolve()
    py_exe = _venv_python(venv_dir)
    created = False
    if not py_exe.is_file():
        builder = venv.EnvBuilder(with_pip=True)
        builder.create(str(venv_dir))
        created = True

    def check_import() -> tuple[bool, str]:
        code = (
            "import json, pathlib, proteus_compat, proteus_automatic_api; "
            "print(json.dumps({'compat': str(pathlib.Path(proteus_compat.__file__).resolve()), "
            "'api_version': getattr(proteus_automatic_api, '__version__', 'unknown')}))"
        )
        proc = subprocess.run(
            [str(py_exe), "-X", "utf8", "-c", code],
            capture_output=True,
            text=True,
        )
        return proc.returncode == 0, proc.stdout.strip() or proc.stderr.strip()

    if not force_reinstall:
        ok, detail = check_import()
        if ok:
            info = json.loads(detail)
            # Ensure it points to this skill's bundled runtime API directory
            if Path(info["compat"]).resolve().parent == RUNTIME_API_DIR.resolve():
                return {
                    "action": "reused",
                    "venv_created": created,
                    "python": str(py_exe),
                    "runtime": info,
                }

    install_method = None
    # Try editable install without build isolation first (works offline if setuptools is present)
    pip_attempts = [
        [str(py_exe), "-m", "pip", "install", "--no-build-isolation", "--no-deps", "-e", str(RUNTIME_DIR)],
        [str(py_exe), "-m", "pip", "install", "--no-deps", "-e", str(RUNTIME_DIR)],
    ]
    for cmd in pip_attempts:
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode == 0:
            install_method = "pip_editable"
            break

    if install_method is None:
        # Pure-stdlib runtime: zero-network .pth fallback guarantees offline success.
        sp = _site_packages(venv_dir)
        sp.mkdir(parents=True, exist_ok=True)
        pth = sp / "proteus_agent_runtime.pth"
        pth.write_text(str(RUNTIME_API_DIR.resolve()) + "\n", encoding="utf-8")
        install_method = "pth_link"

    ok, detail = check_import()
    if not ok:
        raise RuntimeError(f"Runtime verification failed after {install_method}: {detail}")

    return {
        "action": "installed",
        "install_method": install_method,
        "venv_created": created,
        "python": str(py_exe),
        "runtime": json.loads(detail),
    }


def inspect_proteus_via_runtime(py_exe: Path) -> list[dict]:
    code = (
        "import json, proteus_compat; "
        "envs = proteus_compat.Environment.discover_all(); "
        "print(json.dumps([e.report() for e in envs], ensure_ascii=False))"
    )
    proc = subprocess.run([str(py_exe), "-X", "utf8", "-c", code], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"Failed to scan Proteus installations: {proc.stderr.strip()}")
    return json.loads(proc.stdout)


def check_profile_status(profile_path: Path, installs: list[dict]) -> dict:
    if not profile_path.is_file():
        return {"status": "missing", "path": str(profile_path)}
    try:
        data = json.loads(profile_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        return {"status": "corrupt", "path": str(profile_path), "error": str(err)}
    prof_env = data.get("environment", {})
    prof_exe = prof_env.get("executable")
    prof_sha = (prof_env.get("dll_sha256") or {}).get("PDS.EXE")
    for item in installs:
        if item.get("executable") == prof_exe and (item.get("dll_sha256") or {}).get("PDS.EXE") == prof_sha:
            return {
                "status": "ready",
                "path": str(profile_path),
                "version": prof_env.get("version"),
                "ui_language": data.get("ui_language"),
                "capabilities": data.get("capabilities", {}),
            }
    return {
        "status": "stale_version",
        "path": str(profile_path),
        "profile_executable": prof_exe,
        "profile_version": prof_env.get("version"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Bootstrap proteus-agent-skill runtime and discover local tools.")
    parser.add_argument("--venv", type=Path, default=Path(".venv-proteus"), help="Target virtual environment path")
    parser.add_argument("--profile", type=Path, default=Path("proteus-profile.json"), help="Expected profile JSON path")
    parser.add_argument("--reinstall", action="store_true", help="Force reinstall/relink bundled runtime")
    args = parser.parse_args()

    if sys.platform != "win32":
        print(json.dumps({"status": "error", "error": "Proteus automation requires Windows."}, ensure_ascii=False))
        return 2
    if sys.version_info < (3, 10):
        print(json.dumps({"status": "error", "error": f"Python 3.10+ required, got {sys.version}"}, ensure_ascii=False))
        return 2

    try:
        venv_info = ensure_venv_and_runtime(args.venv, force_reinstall=args.reinstall)
        py_exe = Path(venv_info["python"])
        installs = inspect_proteus_via_runtime(py_exe)
        keil = discover_keil_and_gcc()
        profile_path = args.profile.resolve()
        if not profile_path.is_file():
            global_prof = Path.home() / ".proteus-agent" / "proteus-profile.json"
            if global_prof.is_file():
                profile_path = global_prof
        profile_info = check_profile_status(profile_path, installs)

        adapt_script = SKILL_ROOT / "scripts" / "adapt_proteus.py"
        if not installs:
            next_step = "No Proteus 8.x installation detected. Ask user for Proteus path and pass --install."
            next_cmd = None
        elif profile_info["status"] == "ready":
            next_step = "Environment and Proteus profile are ready. Proceed directly to schematic/firmware task."
            next_cmd = None
        else:
            extra = f' --install "{installs[0]["install"]}"' if len(installs) > 1 else ""
            next_step = "Run adapt_proteus.py once to profile this machine's Proteus version and UI menus."
            next_cmd = f'& "{py_exe}" -X utf8 "{adapt_script}"{extra} --out "{args.profile.resolve()}"'

        output = {
            "status": "ok",
            "skill_root": str(SKILL_ROOT),
            "python": str(py_exe),
            "venv": venv_info,
            "proteus_installations": installs,
            "keil_toolchains": keil,
            "profile": profile_info,
            "next_step": next_step,
            "next_command": next_cmd,
        }
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return 0
    except Exception as error:
        print(json.dumps({"status": "error", "error": str(error)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
