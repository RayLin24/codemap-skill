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
    """Locate Chrome/Chromium/Edge using env override and standard platform paths."""
    for env_key in ("CODEMAP_CHROME", "CHROME_PATH", "CHROME_BIN"):
        env_val = (os.environ.get(env_key) or "").strip()
        if env_val and Path(env_val).is_file():
            return env_val
    for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge", "brave-browser"):
        found = shutil.which(name)
        if found:
            return found
    candidates = [
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
        Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
        Path("/usr/bin/google-chrome"),
        Path("/usr/bin/chromium"),
        Path("/usr/bin/chromium-browser"),
        Path("/usr/bin/microsoft-edge"),
    ]
    if sys.platform == "win32":
        candidates.extend(
            [
                Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe",
                Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
                Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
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


def _check_repo_readiness(
    repo: Path,
    out_dir: Path | None = None,
    config_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Inspect a target repository's config, .codemap state, git exclude, prev snapshot, xfg maps, and narratives."""
    import json

    from config import load_project_config

    repo = repo.resolve()
    target_out = (out_dir or (repo / ".codemap")).resolve()
    repo_checks: list[dict[str, Any]] = []

    proj_cfg = load_project_config(repo, config_path)
    if proj_cfg["errors"]:
        repo_checks.append(
            {
                "name": "repo.config",
                "status": "error",
                "required": False,
                "version": Path(proj_cfg["path"]).name if proj_cfg["path"] else "",
                "path": proj_cfg["path"],
                "detail": "; ".join(proj_cfg["errors"][:3]),
                "hint": "Fix invalid keys/values or run `codemap.py init --show` to inspect valid schema",
            }
        )
    elif proj_cfg["found"]:
        warn_count = len(proj_cfg["warnings"])
        repo_checks.append(
            {
                "name": "repo.config",
                "status": "warn" if warn_count else "ok",
                "required": False,
                "version": Path(proj_cfg["path"]).name,
                "path": proj_cfg["path"],
                "detail": (
                    f"loaded with {warn_count} warning(s): {'; '.join(proj_cfg['warnings'][:2])}"
                    if warn_count
                    else "project config loaded and valid"
                ),
                "hint": "",
            }
        )
    else:
        repo_checks.append(
            {
                "name": "repo.config",
                "status": "info",
                "required": False,
                "version": "",
                "path": str(repo / ".codemap.json"),
                "detail": "no .codemap.json / .codemap.toml found; using defaults",
                "hint": f"Optional: run `python scripts/codemap.py init {repo}` to generate a starter config",
            }
        )

    cm_path = target_out / "codemap.json"
    if not cm_path.is_file():
        repo_checks.append(
            {
                "name": "repo.codemap",
                "status": "warn",
                "required": False,
                "version": "",
                "path": str(cm_path),
                "detail": "codemap.json not found; run `codemap.py analyze` first",
                "hint": f"python scripts/codemap.py analyze {repo}",
            }
        )
    else:
        try:
            data = json.loads(cm_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            repo_checks.append(
                {
                    "name": "repo.codemap",
                    "status": "error",
                    "required": False,
                    "version": "",
                    "path": str(cm_path),
                    "detail": f"corrupt codemap.json: {exc}",
                    "hint": f"Re-run `python scripts/codemap.py analyze {repo} --force`",
                }
            )
        else:
            mode = data.get("mode", "single")
            feats = list((data.get("unified_features") if mode == "fullstack" else data.get("features")) or {})
            repo_checks.append(
                {
                    "name": "repo.codemap",
                    "status": "ok",
                    "required": False,
                    "version": f"{mode}, {len(feats)} features",
                    "path": str(cm_path),
                    "detail": f"analyzed at {data.get('generated_at') or 'unknown'}",
                    "hint": "",
                }
            )
            nar_dir = target_out / "narrative"
            bad_json: list[str] = []
            if nar_dir.is_dir():
                for nf in sorted(nar_dir.glob("*.json")):
                    try:
                        parsed = json.loads(nf.read_text(encoding="utf-8"))
                        if not isinstance(parsed, dict):
                            bad_json.append(nf.name)
                    except (OSError, json.JSONDecodeError):
                        bad_json.append(nf.name)
            repo_checks.append(
                {
                    "name": "repo.narratives",
                    "status": "error" if bad_json else "ok",
                    "required": False,
                    "version": f"{len(list(nar_dir.glob('*.json'))) if nar_dir.is_dir() else 0} file(s)",
                    "path": str(nar_dir),
                    "detail": (
                        f"corrupt narrative JSON: {', '.join(bad_json)}"
                        if bad_json
                        else "all narrative JSON files parse cleanly"
                    ),
                    "hint": "" if not bad_json else "Fix invalid JSON syntax and run `codemap.py validate`",
                }
            )

    prev_path = target_out / "codemap.prev.json"
    repo_checks.append(
        {
            "name": "repo.prev_snapshot",
            "status": "ok" if prev_path.is_file() else "info",
            "required": False,
            "version": "",
            "path": str(prev_path),
            "detail": "previous snapshot archived; ready for `codemap.py diff`"
            if prev_path.is_file()
            else "no codemap.prev.json yet (created automatically on second `analyze`)",
            "hint": "",
        }
    )

    xfg_dir = target_out / "xfg"
    xfg_htmls = list(xfg_dir.glob("*/*.html")) if xfg_dir.is_dir() else []
    repo_checks.append(
        {
            "name": "repo.xfg_maps",
            "status": "ok" if xfg_htmls else "info",
            "required": False,
            "version": f"{len(xfg_htmls)} map(s)",
            "path": str(xfg_dir),
            "detail": f"{len(xfg_htmls)} xfg three-pane HTML map(s) found"
            if xfg_htmls
            else "no xfg three-pane maps generated yet (optional: `codemap.py map`)",
            "hint": "",
        }
    )

    git_exclude = repo / ".git" / "info" / "exclude"
    if (repo / ".git").exists():
        has_excl = False
        if git_exclude.is_file():
            try:
                has_excl = ".codemap" in git_exclude.read_text(encoding="utf-8", errors="replace")
            except OSError:
                has_excl = False
        repo_checks.append(
            {
                "name": "repo.git_exclude",
                "status": "ok" if has_excl else "info",
                "required": False,
                "version": "",
                "path": str(git_exclude),
                "detail": ".codemap/ excluded via .git/info/exclude"
                if has_excl
                else ".codemap/ not yet recorded in .git/info/exclude (added automatically on analyze)",
                "hint": "",
            }
        )
    return repo_checks


def run_doctor(
    skill_root: Path | None = None,
    *,
    repo: Path | None = None,
    out_dir: Path | None = None,
    config_path: str | Path | None = None,
) -> dict[str, Any]:
    """Inspect runtime tools, versions, bundled skill files, and optional target repo."""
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

    try:
        import tomllib  # noqa: F401

        has_tomllib = True
    except ModuleNotFoundError:
        has_tomllib = False
    checks.append(
        {
            "name": "tomllib",
            "status": "ok" if has_tomllib else "info",
            "required": False,
            "version": "stdlib" if has_tomllib else "fallback",
            "path": "",
            "detail": "stdlib tomllib available for full .codemap.toml support"
            if has_tomllib
            else "Python 3.10 detected; built-in zero-dep TOML subset fallback active",
            "hint": "",
        }
    )

    stdout_enc = (getattr(sys.stdout, "encoding", None) or "").lower()
    utf8_ok = "utf-8" in stdout_enc or "utf8" in stdout_enc or os.environ.get("PYTHONUTF8") == "1"
    checks.append(
        {
            "name": "encoding",
            "status": "ok" if utf8_ok else "warn",
            "required": False,
            "version": stdout_enc or "unknown",
            "path": "",
            "detail": "UTF-8 stdio encoding ready for Chinese/Unicode narratives"
            if utf8_ok
            else f"stdout encoding is {stdout_enc or 'unknown'}; set PYTHONUTF8=1 if Unicode renders garbled",
            "hint": "" if utf8_ok else "Set PYTHONUTF8=1 in environment",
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

    if repo is not None:
        checks.extend(_check_repo_readiness(repo, out_dir, config_path=config_path))

    core_ok = all(c["status"] == "ok" for c in checks if c["required"]) and not any(
        c["status"] == "error" for c in checks
    )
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
