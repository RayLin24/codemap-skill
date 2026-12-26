"""Cross-platform (Windows/macOS/Linux) URI protocol handler for JetBrains IDEs.

Handles URIs of the form:
  pycharm://open?file=/path/to/file.py&line=42
  webstorm://open?file=/path/to/file.ts&line=12
  idea://open?file=/path/to/File.java&line=88

Locates the matching JetBrains executable across standard platform install
directories, Toolbox scripts, or PATH, and launches `<ide> --line <line> -- <file>`.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

IDE_EXE_MAP = {
    "pycharm": ("pycharm64.exe", "pycharm.exe"),
    "webstorm": ("webstorm64.exe", "webstorm.exe"),
    "idea": ("idea64.exe", "idea.exe"),
    "goland": ("goland64.exe", "goland.exe"),
    "rider": ("rider64.exe", "rider.exe"),
    "rustrover": ("rustrover64.exe", "rustrover.exe"),
    "phpstorm": ("phpstorm64.exe", "phpstorm.exe"),
    "rubymine": ("rubymine64.exe", "rubymine.exe"),
}

IDE_UNIX_BIN = {
    "pycharm": ("pycharm", "pycharm.sh"),
    "webstorm": ("webstorm", "webstorm.sh"),
    "idea": ("idea", "idea.sh"),
    "goland": ("goland", "goland.sh"),
    "rider": ("rider", "rider.sh"),
    "rustrover": ("rustrover", "rustrover.sh"),
    "phpstorm": ("phpstorm", "phpstorm.sh"),
    "rubymine": ("rubymine", "rubymine.sh"),
}

IDE_DIR_PREFIX = {
    "pycharm": "pycharm",
    "webstorm": "webstorm",
    "idea": "intellij idea",
    "goland": "goland",
    "rider": "rider",
    "rustrover": "rustrover",
    "phpstorm": "phpstorm",
    "rubymine": "rubymine",
}

ALL_SCHEMES: tuple[str, ...] = tuple(IDE_EXE_MAP.keys())


def _find_on_path(names: tuple[str, ...]) -> Path | None:
    for name in names:
        for d in os.environ.get("PATH", "").split(os.pathsep):
            if not d:
                continue
            p = Path(d) / name
            if p.is_file():
                return p
    return None


def _find_windows_ide(key: str, prefix: str) -> Path | None:
    exe_names = IDE_EXE_MAP[key]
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
            if prefix in child.name.lower() or key in child.name.lower():
                for exe in exe_names:
                    p = child / "bin" / exe
                    if p.is_file():
                        candidates.append(p)
    if candidates:
        candidates.sort(key=lambda p: str(p).lower(), reverse=True)
        return candidates[0]
    return _find_on_path(exe_names)


def _find_macos_ide(key: str, prefix: str) -> Path | None:
    bin_names = IDE_UNIX_BIN[key]
    home = Path.home()
    app_roots = [
        Path("/Applications"),
        home / "Applications",
        home / "Applications" / "JetBrains Toolbox",
    ]
    candidates: list[Path] = []
    for root in app_roots:
        if not root.is_dir():
            continue
        for child in root.iterdir():
            if not child.is_dir() or not child.name.endswith(".app"):
                continue
            low = child.name.lower()
            if prefix in low or key in low:
                for bname in bin_names:
                    p = child / "Contents" / "MacOS" / bname
                    if p.is_file():
                        candidates.append(p)
    if candidates:
        candidates.sort(key=lambda p: str(p).lower(), reverse=True)
        return candidates[0]

    toolbox_scripts = home / "Library" / "Application Support" / "JetBrains" / "Toolbox" / "scripts"
    for bname in bin_names:
        p = toolbox_scripts / bname
        if p.is_file():
            return p
    return _find_on_path(bin_names)


def _find_linux_ide(key: str, prefix: str) -> Path | None:
    bin_names = IDE_UNIX_BIN[key]
    home = Path.home()
    script_dirs = [
        home / ".local" / "share" / "JetBrains" / "Toolbox" / "scripts",
        home / ".local" / "bin",
    ]
    for sdir in script_dirs:
        if not sdir.is_dir():
            continue
        for bname in bin_names:
            p = sdir / bname
            if p.is_file():
                return p

    install_roots = [
        Path("/opt"),
        Path("/opt/jetbrains"),
        home / ".local" / "share" / "JetBrains" / "Toolbox" / "apps",
        Path("/snap"),
    ]
    candidates: list[Path] = []
    for root in install_roots:
        if not root.is_dir():
            continue
        for child in root.iterdir():
            if not child.is_dir():
                continue
            low = child.name.lower()
            if prefix in low or key in low:
                for bname in bin_names:
                    for rel in (Path("bin") / bname, Path("current") / "bin" / bname):
                        p = child / rel
                        if p.is_file():
                            candidates.append(p)
    if candidates:
        candidates.sort(key=lambda p: str(p).lower(), reverse=True)
        return candidates[0]
    return _find_on_path(bin_names)


def find_ide_executable(scheme: str) -> Path | None:
    key = (scheme or "").lower()
    if key not in IDE_EXE_MAP:
        return None
    prefix = IDE_DIR_PREFIX[key]
    if sys.platform == "win32":
        return _find_windows_ide(key, prefix)
    if sys.platform == "darwin":
        return _find_macos_ide(key, prefix)
    return _find_linux_ide(key, prefix)


_UNC_RE = re.compile(r"^[/\\]{2}")


def _rejects_ide_path(target: str) -> bool:
    """True when the path must not be handed to an IDE process.

    Checked before any filesystem call so a UNC path cannot trigger an
    outbound SMB connection (NTLM credential leak) via stat.
    """
    if not target or any(ord(ch) < 32 for ch in target) or target in {".", ".."}:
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
    if scheme not in IDE_EXE_MAP:
        return 1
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


def generate_linux_desktop_entry(scheme: str, *, python_exe: str | None = None) -> str:
    """Generate an XDG `.desktop` entry for a JetBrains URI scheme on Linux."""
    key = (scheme or "").strip().lower()
    if key not in IDE_EXE_MAP:
        raise ValueError(f"unsupported IDE scheme {scheme!r}; expected one of {', '.join(sorted(IDE_EXE_MAP))}")
    script_path = Path(__file__).resolve()
    py = python_exe or sys.executable
    return "\n".join(
        [
            "[Desktop Entry]",
            "Type=Application",
            f"Name=CodeMap {key.upper()} URI Handler",
            f'Exec="{py}" "{script_path}" %u',
            "StartupNotify=false",
            "NoDisplay=true",
            f"MimeType=x-scheme-handler/{key};",
            "",
        ]
    )


def list_schemes() -> list[dict[str, Any]]:
    """List all supported JetBrains URI schemes and whether an executable is currently detected."""
    items: list[dict[str, Any]] = []
    for key in ALL_SCHEMES:
        exe = find_ide_executable(key)
        items.append(
            {
                "scheme": key,
                "uri_prefix": f"{key}://",
                "found": exe is not None,
                "executable": str(exe) if exe else "",
            }
        )
    return items


def check_scheme(scheme: str) -> dict[str, Any]:
    """Inspect a single IDE scheme for support and local executable discovery."""
    key = (scheme or "").strip().lower()
    supported = key in IDE_EXE_MAP
    exe = find_ide_executable(key) if supported else None
    return {
        "scheme": key,
        "supported": supported,
        "uri_prefix": f"{key}://" if key else "",
        "found": exe is not None,
        "executable": str(exe) if exe else "",
    }


def register_windows_protocols(
    uninstall: bool = False,
    schemes: tuple[str, ...] = ALL_SCHEMES,
) -> list[str]:
    """Register (or remove) HKCU URL protocols for supported JetBrains IDEs."""
    if sys.platform != "win32":
        return []
    import winreg

    script_path = Path(__file__).resolve()
    py_exe = Path(sys.executable)
    pyw_exe = py_exe.with_name("pythonw.exe")
    runner = pyw_exe if pyw_exe.is_file() else py_exe
    cmd_str = f'"{runner}" "{script_path}" "%1"'

    results: list[str] = []
    for scheme in schemes:
        key = scheme.lower()
        if key not in IDE_EXE_MAP:
            continue
        base_key = rf"Software\Classes\{key}"
        if uninstall:
            for sub in (rf"{base_key}\shell\open\command", rf"{base_key}\shell\open", rf"{base_key}\shell", base_key):
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
                except OSError:
                    pass
            results.append(f"removed {key}://")
            continue

        exe = find_ide_executable(key)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base_key) as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, f"URL:CodeMap {key.upper()} Protocol")
            winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{base_key}\shell\open\command") as ck:
            winreg.SetValueEx(ck, "", 0, winreg.REG_SZ, cmd_str)
        status = str(exe) if exe else "(auto-detect on launch)"
        results.append(f"{key}:// -> {status}")
    return results


if __name__ == "__main__":
    argv = sys.argv[1:]
    want_json = "--json" in argv
    args_clean = [a for a in argv if a != "--json"]
    if args_clean and args_clean[0] == "--register":
        for ln in register_windows_protocols(uninstall=False):
            print("REGISTERED:", ln)
    elif args_clean and args_clean[0] == "--uninstall":
        for ln in register_windows_protocols(uninstall=True):
            print("UNINSTALLED:", ln)
    elif len(args_clean) >= 2 and args_clean[0] == "--print-desktop":
        try:
            sys.stdout.write(generate_linux_desktop_entry(args_clean[1]))
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
    elif args_clean and args_clean[0] == "--list-schemes":
        items = list_schemes()
        if want_json:
            print(json.dumps({"platform": sys.platform, "schemes": items}, ensure_ascii=False, indent=2))
        else:
            for it in items:
                status = it["executable"] if it["found"] else "(not detected)"
                print(f"{it['uri_prefix']:<14} {status}")
    elif len(args_clean) >= 2 and args_clean[0] == "--check":
        info = check_scheme(args_clean[1])
        if want_json:
            print(json.dumps(info, ensure_ascii=False, indent=2))
        else:
            if not info["supported"]:
                print(f"UNSUPPORTED: {info['scheme']!r} (supported: {', '.join(ALL_SCHEMES)})")
            else:
                state = info["executable"] if info["found"] else "supported (executable not detected)"
                print(f"{info['uri_prefix']} -> {state}")
        if not info["supported"]:
            raise SystemExit(2)
    elif args_clean:
        raise SystemExit(handle_uri(args_clean[0]))
