"""Version-adaptive Proteus 8.x resource discovery, profile loading, and native UI adapters.

Design principles:
- Zero DLL modification, code injection, memory layout guessing, or version-gate bypasses.
- Unknown menus/dialogs fail closed with actionable diagnostics.
- All sessions own a separately launched PID and support isolated Windows desktops.
- Adapts dynamically to each machine's Proteus 8.x version and UI language via proteus-profile.json.
"""
from __future__ import annotations

from dataclasses import dataclass
import ctypes as c
from ctypes import wintypes as w
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
import uuid
import _winapi

from component_codec import Circuit
from device_library import Library
from proteus_project import Project
from proteus_session import Session, parse_sdf
from simulation import Simulation
import proteus_native as native

CORE_DLLS = ("PDS.EXE", "ISIS.DLL", "WINCORE.DLL", "NETLIST.DLL", "PRIMS.DLL", "VSMDEBUG.DLL")
DEFAULT_PROFILE_NAME = "proteus-profile.json"
GLOBAL_PROFILE_PATH = Path.home() / ".proteus-agent" / DEFAULT_PROFILE_NAME


class _VS_FIXEDFILEINFO(c.Structure):
    _fields_ = [
        ("dwSignature", w.DWORD),
        ("dwStrucVersion", w.DWORD),
        ("dwFileVersionMS", w.DWORD),
        ("dwFileVersionLS", w.DWORD),
        ("dwProductVersionMS", w.DWORD),
        ("dwProductVersionLS", w.DWORD),
        ("dwFileFlagsMask", w.DWORD),
        ("dwFileFlags", w.DWORD),
        ("dwFileOS", w.DWORD),
        ("dwFileType", w.DWORD),
        ("dwFileSubtype", w.DWORD),
        ("dwFileDateMS", w.DWORD),
        ("dwFileDateLS", w.DWORD),
    ]


def get_pe_file_version(path: Path) -> str | None:
    """Read Windows PE FileVersion string (e.g. '8.17.37159.0') using version.dll."""
    target = str(Path(path))
    try:
        ver = c.WinDLL("version", use_last_error=True)
        ver.GetFileVersionInfoSizeW.argtypes = (w.LPCWSTR, c.POINTER(w.DWORD))
        ver.GetFileVersionInfoSizeW.restype = w.DWORD
        ver.GetFileVersionInfoW.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, c.c_void_p)
        ver.GetFileVersionInfoW.restype = w.BOOL
        ver.VerQueryValueW.argtypes = (c.c_void_p, w.LPCWSTR, c.POINTER(c.c_void_p), c.POINTER(w.UINT))
        ver.VerQueryValueW.restype = w.BOOL

        dummy = w.DWORD(0)
        size = ver.GetFileVersionInfoSizeW(target, c.byref(dummy))
        if not size:
            return None
        buf = c.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(target, 0, size, buf):
            return None
        ptr = c.c_void_p()
        length = w.UINT(0)
        if not ver.VerQueryValueW(buf, "\\", c.byref(ptr), c.byref(length)):
            return None
        info = c.cast(ptr, c.POINTER(_VS_FIXEDFILEINFO)).contents
        if info.dwSignature != 0xFEEF04BD:
            return None
        major = (info.dwFileVersionMS >> 16) & 0xFFFF
        minor = info.dwFileVersionMS & 0xFFFF
        build = (info.dwFileVersionLS >> 16) & 0xFFFF
        rev = info.dwFileVersionLS & 0xFFFF
        return f"{major}.{minor}.{build}.{rev}"
    except OSError:
        return None


def _version_tuple(version_str: str | None) -> tuple[int, ...]:
    if not version_str:
        return (0, 0, 0, 0)
    parts = []
    for token in version_str.split("."):
        try:
            parts.append(int(token))
        except ValueError:
            parts.append(0)
    return tuple(parts)


def find_profile_path(explicit: str | Path | None = None) -> Path | None:
    """Locate proteus-profile.json from explicit path, PROTEUS_PROFILE, cwd, or ~/.proteus-agent."""
    candidates: list[Path] = []
    if explicit:
        return Path(explicit).resolve()
    env_path = os.environ.get("PROTEUS_PROFILE")
    if env_path:
        candidates.append(Path(env_path))
    candidates.append(Path.cwd() / DEFAULT_PROFILE_NAME)
    candidates.append(GLOBAL_PROFILE_PATH)
    for item in candidates:
        try:
            resolved = item.resolve()
            if resolved.is_file():
                return resolved
        except OSError:
            continue
    return None


def load_profile(path: str | Path | dict | None = None) -> dict | None:
    """Load a proteus-profile.json dict if available."""
    if isinstance(path, dict):
        return path
    located = find_profile_path(path)
    if located is None or not located.is_file():
        return None
    try:
        data = json.loads(located.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("_profile_path", str(located))
            return data
    except (OSError, ValueError):
        return None
    return None


def _resolve_data_dir(install_root: Path, explicit_data: str | Path | None = None) -> Path | None:
    """Find DATA directory containing LIBRARY and SAMPLES for a given Proteus installation."""
    candidates: list[Path] = []
    if explicit_data:
        candidates.append(Path(explicit_data))
    env_data = os.environ.get("PROTEUS_DATA_DIR")
    if env_data and not explicit_data:
        candidates.append(Path(env_data))

    candidates.append(install_root / "DATA")
    program_data = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
    labcenter_pd = program_data / "Labcenter Electronics"
    candidates.append(labcenter_pd / install_root.name)
    candidates.append(labcenter_pd / "Proteus 8 Professional")
    if labcenter_pd.is_dir():
        for child in sorted(labcenter_pd.iterdir()):
            if child.is_dir() and "proteus" in child.name.lower():
                candidates.append(child)
                if (child / "DATA").is_dir():
                    candidates.append(child / "DATA")

    seen: set[Path] = set()
    for cand in candidates:
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        if (resolved / "LIBRARY").is_dir():
            return resolved
    return None


def _resolve_template(data_dir: Path) -> Path | None:
    preferred = data_dir / "SAMPLES" / "Graph Based Simulation" / "Rescap.pdsprj"
    if preferred.is_file():
        return preferred
    samples = data_dir / "SAMPLES"
    if samples.is_dir():
        for match in samples.rglob("Rescap.pdsprj"):
            if match.is_file():
                return match
        for match in samples.rglob("*.pdsprj"):
            if match.is_file():
                return match
    return None


def _scan_registry_installs() -> list[Path]:
    import winreg

    found: list[Path] = []
    hives = (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER)
    uninstall_key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive in hives:
        for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(hive, uninstall_key, 0, winreg.KEY_READ | view) as root:
                    for index in range(winreg.QueryInfoKey(root)[0]):
                        try:
                            with winreg.OpenKey(root, winreg.EnumKey(root, index)) as key:
                                name = str(winreg.QueryValueEx(key, "DisplayName")[0])
                                if "proteus" in name.lower():
                                    loc = winreg.QueryValueEx(key, "InstallLocation")[0]
                                    if loc:
                                        found.append(Path(str(loc)))
                        except OSError:
                            continue
            except OSError:
                continue
    return found


def _scan_common_dirs() -> list[Path]:
    found: list[Path] = []
    bases = [
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Labcenter Electronics",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Labcenter Electronics",
    ]
    for base in bases:
        if base.is_dir():
            for child in base.iterdir():
                if child.is_dir() and "proteus" in child.name.lower():
                    found.append(child)
    for drive in ("C:", "D:", "E:", "F:"):
        root = Path(drive + "\\")
        if not root.is_dir():
            continue
        try:
            for child in root.iterdir():
                if not child.is_dir():
                    continue
                low = child.name.lower()
                if "proteus" in low:
                    found.append(child)
                elif low in ("program files", "program files (x86)", "software", "eda", "tools", "apps"):
                    try:
                        for sub in child.iterdir():
                            if sub.is_dir() and ("proteus" in sub.name.lower() or "labcenter" in sub.name.lower()):
                                found.append(sub)
                                if (sub / "Proteus 8 Professional").is_dir():
                                    found.append(sub / "Proteus 8 Professional")
                    except OSError:
                        continue
        except OSError:
            continue
    return found


@dataclass(frozen=True)
class Environment:
    install: Path
    data: Path
    template_override: Path | None = None
    version: str | None = None

    @property
    def executable(self) -> Path:
        return self.install / "BIN" / "PDS.EXE"

    @property
    def library(self) -> Path:
        return self.data / "LIBRARY"

    @property
    def template(self) -> Path:
        if self.template_override is not None:
            return self.template_override
        return self.data / "SAMPLES" / "Graph Based Simulation" / "Rescap.pdsprj"

    @property
    def major_minor(self) -> str | None:
        if not self.version:
            return None
        parts = self.version.split(".")
        return ".".join(parts[:2]) if len(parts) >= 2 else self.version

    @classmethod
    def from_install(cls, install: str | Path, data: str | Path | None = None) -> "Environment":
        root = Path(install).resolve()
        exe = root / "BIN" / "PDS.EXE"
        if not exe.is_file():
            raise FileNotFoundError(f"PDS.EXE not found under installation: {root}")
        resource = _resolve_data_dir(root, explicit_data=data)
        if resource is None:
            expected = Path(data) if data else root / "DATA"
            raise FileNotFoundError(f"Missing Proteus LIBRARY directory; set PROTEUS_DATA_DIR: {expected}")
        tpl = _resolve_template(resource)
        if tpl is None:
            raise FileNotFoundError(f"Missing Proteus sample template under {resource / 'SAMPLES'}; set PROTEUS_DATA_DIR")
        return cls(root, resource, template_override=tpl, version=get_pe_file_version(exe))

    @classmethod
    def discover_all(cls) -> list["Environment"]:
        """Return all valid Proteus installations found on this Windows machine, newest first."""
        candidates: list[Path] = []
        env_install = os.environ.get("PROTEUS_INSTALL_DIR")
        if env_install:
            candidates.append(Path(env_install))
        candidates.extend(_scan_registry_installs())
        candidates.extend(_scan_common_dirs())

        seen: set[Path] = set()
        results: list[Environment] = []
        for cand in candidates:
            try:
                root = cand.resolve()
            except OSError:
                continue
            if root in seen or not (root / "BIN" / "PDS.EXE").is_file():
                continue
            seen.add(root)
            try:
                results.append(cls.from_install(root))
            except FileNotFoundError:
                continue
        results.sort(key=lambda item: (_version_tuple(item.version), str(item.install)), reverse=True)
        return results

    @classmethod
    def discover(
        cls,
        install: str | Path | None = None,
        data: str | Path | None = None,
        profile: str | Path | dict | None = None,
    ) -> "Environment":
        """Discover a single Proteus installation. Explicit paths never silently fall back."""
        explicit = install or os.environ.get("PROTEUS_INSTALL_DIR")
        if explicit:
            return cls.from_install(explicit, data=data)

        loaded = load_profile(profile)
        if loaded and isinstance(loaded.get("environment"), dict):
            prof_install = loaded["environment"].get("install")
            prof_data = data or loaded["environment"].get("data")
            if prof_install and (Path(prof_install) / "BIN" / "PDS.EXE").is_file():
                return cls.from_install(prof_install, data=prof_data)

        all_envs = cls.discover_all()
        if len(all_envs) == 1:
            env = all_envs[0]
            if data:
                return cls.from_install(env.install, data=data)
            return env
        if not all_envs:
            raise FileNotFoundError(
                "No Proteus installation found. Install Proteus 8.x or set PROTEUS_INSTALL_DIR."
            )
        summary = [f"{e.install} (v{e.version or 'unknown'})" for e in all_envs]
        raise FileNotFoundError(
            f"Multiple Proteus installations found; set PROTEUS_INSTALL_DIR or run adapt_proteus.py --install: {summary}"
        )

    def dll_hashes(self) -> dict[str, str | None]:
        out: dict[str, str | None] = {}
        for name in CORE_DLLS:
            path = self.executable.parent / name
            out[name] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
        return out

    def report(self) -> dict:
        lib_files = sorted(self.library.glob("*.LIB")) if self.library.is_dir() else []
        return {
            "install": str(self.install),
            "data": str(self.data),
            "executable": str(self.executable),
            "version": self.version,
            "major_minor": self.major_minor,
            "library": str(self.library),
            "lib_count": len(lib_files),
            "template": str(self.template),
            "dll_sha256": self.dll_hashes(),
        }


class ProjectAdapter:
    def __init__(self, environment: Environment | None = None, profile: str | Path | dict | None = None):
        self.profile = load_profile(profile)
        self.environment = environment or Environment.discover(profile=self.profile)

    def read(self, path: str | Path) -> Project:
        return Project(path)

    def create(self, template: str | Path | None = None) -> Circuit:
        return Circuit(
            template or self.environment.template,
            library_directory=self.environment.library,
            seed_project=self.environment.template,
        )

    def open(self, path: str | Path) -> Circuit:
        return Circuit.open(
            path,
            library_directory=self.environment.library,
            seed_project=self.environment.template,
        )

    def library(self) -> Library:
        return Library(self.environment.library)


MENU_ALIASES: dict[str, tuple[str, ...]] = {
    "File/Save Project": ("文件(F)/保存工程(S)", "文件/保存工程", "文件(F)/保存项目(S)"),
    "File/Save Project As": ("文件(F)/工程另存为(A)", "文件/工程另存为", "文件(F)/另存为(A)"),
    "File/Exit Application": ("文件(F)/退出程序(x)", "文件(F)/退出程序(X)", "文件(F)/退出(X)", "文件/退出程序"),
    "File/Export Graphics/Export Bitmap": (
        "文件(F)/输出图像/导出位图文件",
        "文件(F)/导出图形/导出位图",
        "File/Export Graphics/Export Bitmap...",
    ),
    "Tool/Netlist Compiler": ("工具(T)/编译网络表", "工具/编译网络表", "Tools/Netlist Compiler"),
    "Tool/ASCII Data Import Tool": (
        "工具(T)/ASCII数据输入工具",
        "工具(T)/ASCII数据导入工具",
        "Tools/ASCII Data Import Tool",
    ),
    "System/Set Animation Options": (
        "系统(S)/设置动画选项",
        "系统/设置动画选项",
        "System/Set Animation Options...",
    ),
    "Debug/Run Simulation": ("调试(D)/运行仿真", "调试/运行仿真"),
    "Debug/Pause VSM Debugging": ("调试(D)/暂停仿真", "调试/暂停仿真"),
    "Debug/Stop VSM Debugging": ("调试(D)/停止仿真", "调试/停止仿真"),
    "Debug/1. Simulation Log": ("调试(D)/1. Simulation Log", "调试(D)/1. 仿真日志"),
}

BUTTON_ALIASES: dict[str, tuple[str, ...]] = {
    "File(s)": ("文件", "文件(F)"),
    "Logical": ("逻辑的", "逻辑"),
    "Whole Design": ("整个设计", "全部设计"),
    "Flatten": ("展开", "展平"),
    "SDF": ("SDF",),
    "&OK": ("确定(&O)", "确定", "OK"),
    "&Yes": ("是(&Y)", "是", "Yes"),
    "Cancel": ("取消(&C)", "取消", "&Cancel"),
}

DIALOG_ALIASES: dict[str, tuple[str, ...]] = {
    "Save Project As": ("Save Proteus Project", "保存Proteus工程", "工程另存为", "Save As"),
    "Netlist Compiler": ("Netlist Compiler", "编译网络表", "网络表编译器"),
    "Compile Netlist": ("Complile Netlist", "Compile Netlist", "编译网络表", "Save Netlist"),
    "ASCII Data Import": ("ASCII Data Import", "ASCII数据输入", "ASCII数据导入"),
    "Export Bitmap": ("Export Bitmap", "导出位图", "导出位图文件"),
}

# Canonical menu discovery hints for auto-adapting unseen versions/locales.
MENU_DISCOVERY_KEYWORDS: dict[str, tuple[tuple[str, ...], ...]] = {
    "File/Save Project": (("save project",), ("保存工程",), ("保存项目",)),
    "File/Save Project As": (("save project as",), ("工程另存为",), ("项目另存为",), ("另存为",)),
    "File/Exit Application": (("exit application",), ("退出程序",), ("退出应用",)),
    "File/Export Graphics/Export Bitmap": (("export bitmap",), ("导出位图",)),
    "Tool/Netlist Compiler": (("netlist compiler",), ("编译网络表",), ("网络表编译",)),
    "Tool/ASCII Data Import Tool": (("ascii data import",), ("ascii数据输入",), ("ascii数据导入",)),
    "System/Set Animation Options": (("animation options",), ("动画选项",)),
    "Debug/Run Simulation": (("run simulation",), ("运行仿真",)),
    "Debug/Pause VSM Debugging": (("pause vsm",), ("pause simulation",), ("暂停仿真",)),
    "Debug/Stop VSM Debugging": (("stop vsm",), ("stop simulation",), ("停止仿真",)),
    "Debug/1. Simulation Log": (("simulation log",), ("仿真日志",)),
}


def resolve_menu(rows: list[dict], canonical: str, profile: dict | None = None) -> dict:
    """Resolve a canonical menu path against live Proteus menu rows using aliases and learned profile."""
    if profile and isinstance(profile.get("menus"), dict):
        mapped = profile["menus"].get(canonical)
        if isinstance(mapped, dict):
            mapped_path = mapped.get("path")
            if mapped_path:
                exact = [row for row in rows if row["path"] == mapped_path]
                if len(exact) == 1:
                    return exact[0]
            mapped_id = mapped.get("command_id")
            if mapped_id is not None:
                by_id = [row for row in rows if row["command_id"] == mapped_id]
                if len(by_id) == 1:
                    return by_id[0]

    names = (canonical,) + MENU_ALIASES.get(canonical, ())
    if canonical.startswith("Graph/"):
        suffix = canonical.split("/", 1)[1]
        graph_prefixes = ["图表(G)/", "图表/"]
        if profile and isinstance(profile.get("graph_menu_prefix"), str):
            graph_prefixes.insert(0, profile["graph_menu_prefix"].rstrip("/") + "/")
        names += tuple(prefix + suffix for prefix in graph_prefixes)
    found = [row for row in rows if row["path"] in names]
    if len(found) != 1:
        raise ValueError(f"Missing or ambiguous menu {canonical}: {found}")
    return found[0]


def discover_canonical_menus(rows: list[dict]) -> tuple[dict[str, dict], list[str]]:
    """Best-effort discovery of canonical menu mappings from a live Proteus menu dump."""
    discovered: dict[str, dict] = {}
    unmatched: list[str] = []
    for canonical in MENU_DISCOVERY_KEYWORDS:
        try:
            row = resolve_menu(rows, canonical)
            discovered[canonical] = {"path": row["path"], "command_id": row["command_id"], "method": "alias"}
            continue
        except ValueError:
            pass

        matched_row = None
        for kw_group in MENU_DISCOVERY_KEYWORDS[canonical]:
            hits = [
                row for row in rows
                if all(kw in row["path"].lower() for kw in kw_group)
            ]
            # Avoid matching "Save Project As" when looking for "Save Project"
            if canonical == "File/Save Project":
                hits = [r for r in hits if "as" not in r["path"].lower().split("/")[-1] and "另存" not in r["path"]]
            if len(hits) == 1:
                matched_row = hits[0]
                break
        if matched_row is not None:
            discovered[canonical] = {
                "path": matched_row["path"],
                "command_id": matched_row["command_id"],
                "method": "keyword",
            }
        else:
            unmatched.append(canonical)
    return discovered, unmatched


class _Startup(c.Structure):
    _fields_ = [
        ("cb", w.DWORD), ("reserved", w.LPWSTR), ("desktop", w.LPWSTR),
        ("title", w.LPWSTR), ("coords", w.DWORD * 8), ("show", w.WORD),
        ("size_reserved", w.WORD), ("reserved2", c.c_void_p),
        ("std_in", w.HANDLE), ("std_out", w.HANDLE), ("std_err", w.HANDLE),
    ]


class _ProcInfo(c.Structure):
    _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]


class PrivateProcess:
    """Spawn a Windows GUI process on a private WinSta0 desktop so the user's desktop stays untouched."""

    def __init__(self, args: list[str], desktop_name: str):
        self.args = args
        startup = _Startup(cb=c.sizeof(_Startup), desktop="WinSta0\\" + desktop_name)
        proc = _ProcInfo()
        create = c.WinDLL("kernel32", use_last_error=True).CreateProcessW
        create.argtypes = (
            w.LPCWSTR, w.LPWSTR, c.c_void_p, c.c_void_p, w.BOOL, w.DWORD,
            c.c_void_p, w.LPCWSTR, c.POINTER(_Startup), c.POINTER(_ProcInfo),
        )
        cmd = c.create_unicode_buffer(subprocess.list2cmdline(args))
        if not create(args[0], cmd, None, None, False, 0, None, None, c.byref(startup), c.byref(proc)):
            raise c.WinError(c.get_last_error())
        self._handle = proc.process
        self.pid = proc.pid
        _winapi.CloseHandle(proc.thread)

    @property
    def returncode(self):
        return self.poll()

    def poll(self):
        return None if _winapi.WaitForSingleObject(self._handle, 0) else _winapi.GetExitCodeProcess(self._handle)

    def terminate(self):
        _winapi.TerminateProcess(self._handle, 1)

    def wait(self, timeout: float = 5.0):
        if _winapi.WaitForSingleObject(self._handle, int(timeout * 1000)):
            raise TimeoutError("Private Proteus process failed to exit")
        return _winapi.GetExitCodeProcess(self._handle)


class IsolatedDesktop:
    """Context manager running AdaptiveSession on an isolated Windows desktop (no focus stealing)."""

    def __init__(self, enabled: bool = True, prefix: str = "ProteusAgent"):
        self.enabled = enabled
        self.prefix = prefix
        self._user = c.WinDLL("user32", use_last_error=True)
        self._kernel = c.WinDLL("kernel32")
        self._old_desktop = None
        self._desktop = None
        self._orig_popen = None
        self.desktop_name = ""

    def __enter__(self):
        if not self.enabled:
            return self
        u = self._user
        u.GetThreadDesktop.argtypes = (w.DWORD,)
        u.GetThreadDesktop.restype = w.HANDLE
        u.CreateDesktopW.argtypes = (w.LPCWSTR, w.LPCWSTR, c.c_void_p, w.DWORD, w.DWORD, c.c_void_p)
        u.CreateDesktopW.restype = w.HANDLE
        u.SetThreadDesktop.argtypes = (w.HANDLE,)
        u.CloseDesktop.argtypes = (w.HANDLE,)

        self._old_desktop = u.GetThreadDesktop(self._kernel.GetCurrentThreadId())
        self.desktop_name = f"{self.prefix}-{uuid.uuid4().hex[:10]}"
        self._desktop = u.CreateDesktopW(self.desktop_name, None, None, 0, 0x01FF, None)
        if not self._desktop:
            raise c.WinError(c.get_last_error())
        if not u.SetThreadDesktop(self._desktop):
            u.CloseDesktop(self._desktop)
            self._desktop = None
            raise c.WinError(c.get_last_error())

        self._orig_popen = subprocess.Popen
        dname = self.desktop_name

        def _popen_on_private(*args, **kwargs):
            return PrivateProcess(args[0], dname)

        subprocess.Popen = _popen_on_private
        return self

    def restore_popen(self):
        if self._orig_popen is not None:
            subprocess.Popen = self._orig_popen
            self._orig_popen = None

    def __exit__(self, exc_type, exc, tb):
        self.restore_popen()
        if self._desktop is not None:
            self._user.SetThreadDesktop(self._old_desktop)
            self._user.CloseDesktop(self._desktop)
            self._desktop = None


class AdaptiveSession(Session):
    """Profile-driven Proteus 8.x native session supporting English, Chinese, and custom builds."""

    def __init__(self, project, executable=None, *, profile=None):
        self.profile = load_profile(profile)
        exe = executable or Environment.discover(profile=self.profile).executable
        super().__init__(project, exe, visible=True)

    def _dialog_titles(self, key: str) -> tuple[str, ...]:
        titles: list[str] = []
        if self.profile and isinstance(self.profile.get("dialogs"), dict):
            learned = self.profile["dialogs"].get(key)
            if isinstance(learned, str):
                titles.append(learned)
            elif isinstance(learned, list):
                titles.extend(str(x) for x in learned)
        titles.extend(DIALOG_ALIASES.get(key, (key,)))
        return tuple(dict.fromkeys(titles))

    def _find_dialog_any(self, titles: tuple[str, ...], *, require_file_edit: bool = False):
        def find():
            rows = [
                row for row in native.windows(self.pid)
                if row["cls"] == "#32770" and row["enabled"]
            ]
            exact = [row for row in rows if row["title"] in titles]
            if len(exact) == 1:
                return exact[0]
            if require_file_edit:
                file_dlgs = [
                    row for row in rows
                    if any(ch["cls"] == "Edit" and ch["control_id"] == 1148 for ch in row["children"])
                ]
                if len(file_dlgs) == 1:
                    return file_dlgs[0]
            return None
        return self._wait(find)

    def menu_items(self) -> list[dict]:
        window = self._wait(self._ready)
        menu = native.u.GetMenu(window["hwnd"])
        # Ask Proteus to update menu enable bits cleanly via WM_INITMENUPOPUP.
        for index in range(native.u.GetMenuItemCount(menu)):
            submenu = native.u.GetSubMenu(menu, index)
            if submenu:
                result = c.c_size_t()
                if not native.u.SendMessageTimeoutW(
                    window["hwnd"], 0x117, submenu, index, 2, 3000, c.byref(result)
                ):
                    raise RuntimeError("Proteus menu refresh timed out")
        return native.menus(menu)

    def menu(self, path: str):
        window = self._wait(self._ready)
        row = resolve_menu(self.menu_items(), path, profile=self.profile)
        if not row["enabled"]:
            raise ValueError(f"Disabled menu: {path}")
        if not native.u.PostMessageW(window["hwnd"], 0x111, row["command_id"], 0):
            raise c.WinError(c.get_last_error())

    def _click(self, dialog, label):
        extra = ()
        if self.profile and isinstance(self.profile.get("buttons"), dict):
            mapped = self.profile["buttons"].get(label)
            if isinstance(mapped, str):
                extra = (mapped,)
            elif isinstance(mapped, list):
                extra = tuple(str(x) for x in mapped)
        labels = (label,) + extra + BUTTON_ALIASES.get(label, ())
        buttons = [item for item in dialog["children"] if item["cls"] == "Button" and item["enabled"]]
        found = [item for item in buttons if item["title"] in labels]
        if len(found) != 1:
            raise ValueError(
                f"{dialog['title']}: missing or ambiguous button {label!r}. "
                f"Available: {[item['title'] for item in buttons]}"
            )
        return Session._click(dialog, found[0]["title"])

    def _fill_file_dialog(self, dialog: dict, path: Path):
        edits = [
            item for item in dialog["children"]
            if item["cls"] == "Edit" and item["control_id"] == 1148
        ]
        if len(edits) != 1:
            raise ValueError(f"Unrecognized native filename control in dialog {dialog['title']!r}")
        buffer, result = c.create_unicode_buffer(str(path)), c.c_size_t()
        if (
            not native.u.SendMessageTimeoutW(edits[0]["hwnd"], 0xC, 0, c.addressof(buffer), 2, 3000, c.byref(result))
            or not result.value
        ):
            raise RuntimeError("Could not set native filename")
        if not native.u.PostMessageW(dialog["hwnd"], 0x111, 1, 0):
            raise c.WinError(c.get_last_error())

    def export_netlist(self, destination):
        destination = Path(destination).resolve()
        if destination.exists():
            raise FileExistsError(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        self.menu("Tool/Netlist Compiler")
        dialog = self._find_dialog_any(self._dialog_titles("Netlist Compiler"))
        for label in ("File(s)", "Logical", "Whole Design", "Flatten", "SDF", "&OK"):
            self._click(dialog, label)
        chooser = self._find_dialog_any(self._dialog_titles("Compile Netlist"), require_file_edit=True)
        self._fill_file_dialog(chooser, destination)
        self._wait(lambda: destination.exists() and self._ready())
        raw = destination.read_bytes()
        for enc in ("utf-8", "gbk", "cp1252"):
            try:
                return parse_sdf(raw.decode(enc))
            except UnicodeDecodeError:
                continue
        return parse_sdf(raw.decode("cp1252", errors="replace"))

    def save(self):
        before = self.project.stat().st_mtime_ns
        self.menu("File/Save Project")
        handled = set()
        version_notice_re = re.compile(
            r"(File will be saved in version\s+\d+\.\d+\s+format\.|文件将保存为\s*\d+\.\d+\s*格式)",
            re.IGNORECASE,
        )

        def saved():
            for dialog in native.windows(self.pid):
                if dialog["cls"] != "#32770":
                    continue
                texts = [child["title"] for child in dialog["children"] if child["cls"] == "Static"]
                if any("Application failed to save project file" in text for text in texts):
                    raise RuntimeError("Proteus reported: Application failed to save project file")
                if dialog["hwnd"] not in handled and any(version_notice_re.search(text) for text in texts):
                    self._click(dialog, "&OK")
                    handled.add(dialog["hwnd"])
            return self.project.stat().st_mtime_ns != before and self._ready()

        self._wait(saved)
        return self.project

    def save_as(self, destination):
        """Native upgrade/save into a new file; original bytes remain untouched."""
        from zipfile import ZipFile

        destination = Path(destination).resolve()
        if destination.suffix.lower() != ".pdsprj":
            raise ValueError("Expected a .pdsprj destination")
        if destination.exists():
            raise FileExistsError(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        source = self.project
        before = hashlib.sha256(source.read_bytes()).digest()
        self.menu("File/Save Project As")
        dialog = self._find_dialog_any(self._dialog_titles("Save Project As"), require_file_edit=True)
        self._fill_file_dialog(dialog, destination)

        def saved():
            rows = native.windows(self.pid)
            return destination.is_file() and any(
                row["enabled"]
                and row["title"].startswith(destination.stem + " - ")
                and native.u.GetMenu(row["hwnd"])
                for row in rows
            )

        self._wait(saved)
        self.project = destination
        with ZipFile(destination) as archive:
            if archive.testzip() is not None:
                raise RuntimeError("Native save produced an invalid ZIP member")
        if hashlib.sha256(source.read_bytes()).digest() != before:
            raise RuntimeError("Original file changed during Save As")
        return destination


class AdaptiveSimulation(Simulation):
    """Version-aware VSM simulation wrapper.

    Uses verified menu state on all Proteus 8.x versions; delegates precise timing /
    memory-coupled controls to upstream Simulation ONLY when DLL fingerprints match.
    """

    def _menu(self, path):
        return self.session.menu(path)

    @property
    def precise_time_supported(self) -> bool:
        return bool(getattr(self, "_known_status_layout", False))

    def status(self):
        code = self.session.process.poll()
        if code is not None:
            return {"state": "exited", "returncode": code, "simulation_seconds": None}
        window = self.session._ready()
        if not window:
            return {
                "state": "blocked",
                "simulation_seconds": None,
                "windows": native.windows(self.session.pid),
            }
        rows = self.session.menu_items()
        pause = resolve_menu(rows, "Debug/Pause VSM Debugging", profile=getattr(self.session, "profile", None))["enabled"]
        stop = resolve_menu(rows, "Debug/Stop VSM Debugging", profile=getattr(self.session, "profile", None))["enabled"]
        return {
            "state": "running" if pause else "paused" if stop else "stopped",
            "simulation_seconds": None,
            "evidence": "native_menu_enabled_state",
            "precise_time_supported": self.precise_time_supported,
        }

    def run_for(self, *args, **kwargs):
        if self.precise_time_supported:
            return super().run_for(*args, **kwargs)
        raise NotImplementedError(
            "Precise timer breakpoint requires verified 8.16 DLL fingerprints; "
            "use start()/pause()/stop() or isolated-desktop verification on this Proteus build."
        )

    def log(self):
        if self.precise_time_supported:
            return super().log()
        raise NotImplementedError(
            "Automatic Simulation Log copy is not verified on this Proteus build; "
            "use Select All / Copy to Clipboard in Simulation Log or native SDF/bitmap checks."
        )

    def _control_rows(self):
        if self.precise_time_supported:
            return super()._control_rows()
        raise NotImplementedError("Actuator memory layout is not verified on this Proteus build.")


# Backwards-compatible aliases for existing Proteus 8.17 scripts.
Session817 = AdaptiveSession
Simulation817 = AdaptiveSimulation


_ISIS_SECTION = b"ISIS CIRCUIT FILE\x1a\0"
_DEFAULT_SHEET_PAIR = (25400000, 17780000)  # 10 in x 7 in (0.1 in = 254000)


def canonical_nets(nets: list[list[tuple[str, str]]]) -> list[list[tuple[str, str]]]:
    """Return order-independent canonicalized nets for save/reopen equality checks with branched junctions."""
    return sorted(sorted(tuple(pin) for pin in net) for net in nets)


def set_left_label_offset(
    circuit,
    term_id: str,
    name: str,
    contact_xy: tuple[int, int],
    *,
    grid: int = 254000,
    char_width_g: float = 0.68,
    pad_g: float = 2.2,
) -> tuple[int, int]:
    """Shift left-aligned $TERDEFAULT text cleanly to the LEFT of a left-facing terminal contact.

    Proteus $TERDEFAULT terminal labels are left-justified; on left-facing pins (rotation=0),
    the default $MKRLABEL anchor causes text longer than ~2 chars to run rightwards across
    the terminal circle, wire stub, and component pin numbers.
    """
    lx = int(contact_xy[0]) - int(len(name) * char_width_g * grid) - int(pad_g * grid)
    ly = int(contact_xy[1])
    for item in circuit._terminals:
        if item["id"] == term_id:
            item["label"] = {"position": (lx, ly)}
            return (lx, ly)
    raise KeyError(f"Terminal id {term_id!r} not found")


def make_frameless_wide_canvas(
    pdsprj_path: str | Path,
    width_in: float = 22.0,
    height_in: float = 14.0,
    out_path: str | Path | None = None,
) -> Path:
    """Strip the cramped __DEFAULT__ frame/title block and expand Proteus sheet size to an open canvas.

    Safe to call on an offline-saved draft .pdsprj before inject_gbk_texts() and native Save As.
    """
    import struct
    from zipfile import ZIP_DEFLATED, ZipFile

    src = Path(pdsprj_path)
    dst = Path(out_path) if out_path is not None else src
    with ZipFile(src, "r") as zin:
        items = {name: zin.read(name) for name in zin.namelist()}

    dsn = items["ROOT.DSN"]
    matches = [m.start() for m in re.finditer(re.escape(_ISIS_SECTION), dsn)]
    if len(matches) < 2:
        raise RuntimeError("Expected root and __DEFAULT__ sheet sections in ROOT.DSN")
    root_sec, def_sec = matches[0], matches[1]

    old_dir, = struct.unpack_from("<I", dsn, root_sec - 4)
    obj_marker = b"OBJECT DATA\0"
    def_obj = dsn.find(obj_marker, def_sec)
    if def_obj < 0 or def_obj >= old_dir:
        raise RuntimeError("Could not locate OBJECT DATA in __DEFAULT__ sheet")

    obj_start = def_obj + len(obj_marker)
    new_def_body = dsn[def_sec:obj_start] + b"\xff"
    old_def_len = old_dir - def_sec
    new_dir = old_dir + (len(new_def_body) - old_def_len)

    new_dsn = bytearray()
    new_dsn.extend(dsn[: root_sec - 4])
    new_dsn.extend(struct.pack("<I", new_dir))
    new_dsn.extend(dsn[root_sec:def_sec])
    new_dsn.extend(new_def_body)
    new_dsn.extend(dsn[old_dir:])

    old_pair = struct.pack("<ii", *_DEFAULT_SHEET_PAIR)
    new_pair = struct.pack("<ii", int(round(width_in * 2540000)), int(round(height_in * 2540000)))
    items["ROOT.DSN"] = bytes(new_dsn).replace(old_pair, new_pair)

    dst.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(dst, "w", compression=ZIP_DEFLATED) as zout:
        for name, data in items.items():
            zout.writestr(name, data)
    return dst
