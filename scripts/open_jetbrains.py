"""Windows/macOS URI protocol handler for standalone JetBrains IDEs (PyCharm, WebStorm, IDEA).

Handles URIs of the form:
  pycharm://open?file=D:/path/to/file.py&line=42
  webstorm://open?file=D:/path/to/file.ts&line=12
  idea://open?file=D:/path/to/File.java&line=88

Locates the matching JetBrains executable (running process first, then standard install
directories) and launches `<ide>.exe --line <line> <file>` with zero console flicker.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

IDE_EXE_MAP = {
    "pycharm": ("pycharm64.exe", "pycharm.exe"),
    "webstorm": ("webstorm64.exe", "webstorm.exe"),
    "idea": ("idea64.exe", "idea.exe"),
    "goland": ("goland64.exe", "goland.exe"),
}

IDE_DIR_PREFIX = {
    "pycharm": "pycharm",
    "webstorm": "webstorm",
    "idea": "intellij idea",
    "goland": "goland",
}


def find_ide_executable(scheme: str) -> Path | None:
    exe_names = IDE_EXE_MAP.get(scheme.lower())
    if not exe_names:
        return None
    prefix = IDE_DIR_PREFIX[scheme.lower()]

    # 1. Check standard JetBrains installation folders across C:/D:/E: and LocalAppData
    search_roots = [
        Path(r"D:\Program Files\JetBrains"),
        Path(r"C:\Program Files\JetBrains"),
        Path(r"D:\Programs\JetBrains"),
        Path(r"C:\Programs\JetBrains"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs",
        Path(os.environ.get("LOCALAPPDATA", "")) / "JetBrains" / "Toolbox" / "apps",
    ]
    candidates: list[Path] = []
    for root in search_roots:
        if not root.is_dir():
            continue
        for child in root.iterdir():
            if not child.is_dir():
                continue
            if prefix in child.name.lower() or scheme.lower() in child.name.lower():
                for exe in exe_names:
                    p = child / "bin" / exe
                    if p.is_file():
                        candidates.append(p)
    if candidates:
        # Pick newest version folder alphabetically descending (e.g. 2026.2 > 2025.3)
        candidates.sort(key=lambda p: str(p).lower(), reverse=True)
        return candidates[0]

    # 2. Fallback: check PATH
    for exe in exe_names:
        for d in os.environ.get("PATH", "").split(os.pathsep):
            p = Path(d) / exe
            if p.is_file():
                return p
    return None


_UNC_RE = re.compile(r"^[/\\]{2}")


def _rejects_ide_path(target: str) -> bool:
    """True when the path must not be handed to an IDE process.

    Checked before any filesystem call so a UNC path cannot trigger an
    outbound SMB connection (NTLM credential leak) via stat.
    """
    if not target or "\x00" in target or target in {".", ".."}:
        return True
    base = os.path.basename(target)
    # IDE launchers treat a leading dash as their own flag or subcommand.
    if target.startswith("-") or base.startswith("-"):
        return True
    # UNC, device namespace (\\.\ , \\?\ ), and scheme-relative //host/share.
    if _UNC_RE.match(target) or _UNC_RE.match(target.replace("/", "\\")):
        return True
    return False


def jetbrains_target(raw_uri: str) -> tuple[str, str] | None:
    """Return (path, line) for a URI that is safe to open, else None.

    ``parse_qs`` already percent-decodes once. A second ``unquote`` would turn
    ``%255C%255C`` back into a UNC path and would corrupt names that contain
    a literal percent sign.
    """
    parsed = urlparse(raw_uri)
    qs = parse_qs(parsed.query, keep_blank_values=False)
    file_vals = qs.get("file") or []
    if not file_vals or not str(file_vals[0]).strip():
        return None
    target = str(file_vals[0]).strip()
    # Windows drive path sometimes arrives as /D:/repo/file.py
    if len(target) >= 3 and target[0] == "/" and target[2] == ":":
        target = target[1:]
    target = os.path.normpath(target)
    if _rejects_ide_path(target):
        return None
    try:
        if not Path(target).is_file():
            return None
    except OSError:
        return None
    line_vals = qs.get("line") or ["1"]
    line_num = "".join(ch for ch in str(line_vals[0]) if ch.isdigit()) or "1"
    return target, line_num


def handle_uri(raw_uri: str) -> int:
    parsed = urlparse(raw_uri)
    scheme = (parsed.scheme or "").lower()
    opened = jetbrains_target(raw_uri)
    if opened is None:
        return 1
    target_file, line_num = opened

    exe = find_ide_executable(scheme)
    if not exe:
        return 2

    creation_flags = 0
    if sys.platform == "win32":
        creation_flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)

    # ``--`` keeps a file whose name is a subcommand (diff, format, …) from
    # being parsed as a launcher flag.
    subprocess.Popen(
        [str(exe), "--line", line_num, "--", target_file],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creation_flags,
    )
    return 0


def register_windows_protocols(uninstall: bool = False) -> list[str]:
    """Register (or remove) HKCU URL protocols for pycharm://, webstorm://, idea://."""
    if sys.platform != "win32":
        return []
    import winreg

    script_path = Path(__file__).resolve()
    py_exe = Path(sys.executable)
    pyw_exe = py_exe.with_name("pythonw.exe")
    runner = pyw_exe if pyw_exe.is_file() else py_exe
    cmd_str = f'"{runner}" "{script_path}" "%1"'

    results: list[str] = []
    for scheme in ("pycharm", "webstorm", "idea"):
        base_key = rf"Software\Classes\{scheme}"
        if uninstall:
            for sub in (rf"{base_key}\shell\open\command", rf"{base_key}\shell\open", rf"{base_key}\shell", base_key):
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
                except OSError:
                    pass
            results.append(f"removed {scheme}://")
            continue

        exe = find_ide_executable(scheme)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base_key) as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, f"URL:CodeMap {scheme.upper()} Protocol")
            winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{base_key}\shell\open\command") as ck:
            winreg.SetValueEx(ck, "", 0, winreg.REG_SZ, cmd_str)
        status = str(exe) if exe else "(auto-detect on launch)"
        results.append(f"{scheme}:// -> {status}")
    return results


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "--register":
        for ln in register_windows_protocols(uninstall=False):
            print("REGISTERED:", ln)
    elif len(sys.argv) >= 2 and sys.argv[1] == "--uninstall":
        for ln in register_windows_protocols(uninstall=True):
            print("UNINSTALLED:", ln)
    elif len(sys.argv) >= 2:
        raise SystemExit(handle_uri(sys.argv[1]))
