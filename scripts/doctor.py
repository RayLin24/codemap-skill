"""Environment and bundled-asset diagnostics for the codemap CLI (`codemap.py doctor`)."""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

SKILL_ROOT = Path(__file__).resolve().parent.parent

REQUIRED_ASSETS = (
    "manifest.json",
    "templates/viewer_template.html",
    "vendor/xfg-coding-map/assets/code-map-template.html",
    "vendor/xfg-coding-map/assets/vendor/mermaid.min.js",
    "vendor/xfg-coding-map/scripts/build-map.mjs",
    "vendor/xfg-coding-map/scripts/validate-map.js",
)


def _cmd_version(binary: str, flag: str = "--version") -> str:
    try:
        proc = subprocess.run(
            [binary, flag],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    out = (proc.stdout or proc.stderr or "").strip()
    return out.splitlines()[0].strip() if out else ""


def _parse_major(version_text: str) -> int | None:
    m = re.search(r"v?(\d+)\.\d+", version_text or "")
    return int(m.group(1)) if m else None


def find_chrome_binary() -> str | None:
    """Locate Chrome/Chromium using the same conventions as vendor/xfg-coding-map/scripts/render-map.mjs."""
    for name in ("google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    candidates = [
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
        Path("/usr/bin/google-chrome"),
        Path("/usr/bin/chromium"),
        Path("/usr/bin/chromium-browser"),
    ]
    if sys.platform == "win32":
        candidates.extend(
            [
                Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe",
                Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
            ]
        )
    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def _uv_install_hint() -> str:
    if sys.platform == "win32":
        return "winget install astral-sh.uv"
    return "curl -LsSf https://astral.sh/uv/install.sh | sh"


def run_doctor(skill_root: Path | None = None) -> dict[str, Any]:
    """Inspect runtime tools, versions, and bundled skill files."""
    root = (skill_root or SKILL_ROOT).resolve()
    checks: list[dict[str, Any]] = []

    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    py_ok = sys.version_info >= (3, 10)
    checks.append(
        {
            "name": "python",
            "status": "ok" if py_ok else "error",
            "required": True,
            "version": py_ver,
            "path": sys.executable,
            "detail": "Python >= 3.10 satisfied" if py_ok else "Python 3.10+ is required",
            "hint": "" if py_ok else "Upgrade to Python 3.10 or newer",
        }
    )

    uvx_path = shutil.which("uvx")
    uvx_ver = _cmd_version(uvx_path) if uvx_path else ""
    checks.append(
        {
            "name": "uvx",
            "status": "ok" if uvx_path else "warn",
            "required": False,
            "version": uvx_ver,
            "path": uvx_path or "",
            "detail": "ready for local AST scan via graphifyy[sql]==0.9.102"
            if uvx_path
            else "not found; `analyze` requires uvx unless `--skip-graphify` is used",
            "hint": "" if uvx_path else f"Install uv: {_uv_install_hint()}",
        }
    )

    git_path = shutil.which("git")
    git_ver = _cmd_version(git_path) if git_path else ""
    checks.append(
        {
            "name": "git",
            "status": "ok" if git_path else "warn",
            "required": False,
            "version": git_ver,
            "path": git_path or "",
            "detail": "ready for .git/info/exclude, status staleness, and S2/S4 diff maps"
            if git_path
            else "not found; .git/info/exclude and git diff scenarios (S2/S4) unavailable",
            "hint": "" if git_path else "Install Git and ensure `git` is on PATH",
        }
    )

    node_path = shutil.which("node")
    node_ver = _cmd_version(node_path) if node_path else ""
    node_major = _parse_major(node_ver)
    checks.append(
        {
            "name": "node",
            "status": "ok" if node_path else "warn",
            "required": False,
            "version": node_ver,
            "path": node_path or "",
            "detail": (
                "ready for xfg three-pane map build and CDP render check"
                if (node_path and node_major is not None and node_major >= 22)
                else (
                    "ready for xfg three-pane map build (Node 22+ needed for CDP render-map.mjs)"
                    if node_path
                    else "not found; optional three-pane map (`map` / `render --map`) unavailable"
                )
            ),
            "hint": "" if node_path else "Install Node.js 22+ (https://nodejs.org)",
        }
    )

    chrome_path = find_chrome_binary()
    checks.append(
        {
            "name": "chrome",
            "status": "ok" if chrome_path else "info",
            "required": False,
            "version": "",
            "path": chrome_path or "",
            "detail": "ready for optional headless CDP render-map.mjs verification"
            if chrome_path
            else "not found; optional CDP render-map.mjs verification unavailable",
            "hint": "" if chrome_path else "Install Google Chrome or Chromium, or pass --chrome to render-map.mjs",
        }
    )

    missing_assets = [rel for rel in REQUIRED_ASSETS if not (root / rel).is_file()]
    checks.append(
        {
            "name": "assets",
            "status": "ok" if not missing_assets else "error",
            "required": True,
            "version": f"{len(REQUIRED_ASSETS) - len(missing_assets)}/{len(REQUIRED_ASSETS)}",
            "path": str(root),
            "detail": "all bundled templates and vendor map scripts present"
            if not missing_assets
            else f"missing bundled file(s): {', '.join(missing_assets)}",
            "hint": "" if not missing_assets else "Re-copy the full codemap-skill directory including templates/ and vendor/",
        }
    )

    core_ok = all(c["status"] == "ok" for c in checks if c["required"])
    capabilities = {
        "analyze_ast": bool(py_ok and uvx_path),
        "render_viewer": bool(py_ok and not missing_assets),
        "validate": bool(py_ok),
        "git_incremental": bool(py_ok and git_path),
        "three_pane_map": bool(py_ok and node_path and not missing_assets),
        "cdp_render_check": bool(node_path and node_major is not None and node_major >= 22 and chrome_path),
    }

    return {
        "ok": core_ok,
        "platform": platform.system(),
        "skill_root": str(root),
        "checks": checks,
        "capabilities": capabilities,
    }


def format_doctor_report(report: dict[str, Any]) -> str:
    """Format a doctor report dict as a concise terminal summary."""
    lines = [
        f"CODEMAP DOCTOR  status={'OK' if report['ok'] else 'ERROR'}  platform={report['platform']}",
        f"skill_root: {report['skill_root']}",
        "",
        "Checks:",
    ]
    for chk in report["checks"]:
        badge = chk["status"].upper().ljust(5)
        ver = f" ({chk['version']})" if chk.get("version") else ""
        lines.append(f"  [{badge}] {chk['name']}{ver} — {chk['detail']}")
        if chk.get("hint"):
            lines.append(f"          hint: {chk['hint']}")
    caps = report["capabilities"]
    ready = [k for k, v in caps.items() if v]
    unavailable = [k for k, v in caps.items() if not v]
    lines.append("")
    lines.append(f"Ready capabilities ({len(ready)}): {', '.join(ready) or 'none'}")
    if unavailable:
        lines.append(f"Unavailable ({len(unavailable)}): {', '.join(unavailable)}")
    return "\n".join(lines)
