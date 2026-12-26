"""Per-project configuration loader, validator, and starter generator for codemap.

Zero third-party dependencies (Python 3.10+ stdlib only):
- Supports `.codemap.json`, `.codemap.toml` (via stdlib `tomllib` on Python 3.11+ with a
  clean zero-dep TOML subset fallback on Python 3.10), and `.codemap/config.json`.
- Provides strict validation without crashing analysis, safe path resolution for
  `frontend` / `backend` entries, and starter config generation for `codemap.py init`.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

try:
    import tomllib as _tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 fallback
    _tomllib = None  # type: ignore[assignment]

CONFIG_FILENAMES = (
    ".codemap.json",
    ".codemap.toml",
    ".codemap/config.json",
)

VALID_IDES = {
    "auto",
    "cursor",
    "vscode",
    "idea",
    "pycharm",
    "webstorm",
    "goland",
    "rider",
    "rustrover",
    "phpstorm",
    "rubymine",
    "antigravity",
}

ALLOWED_CONFIG_KEYS = {
    "excludes",
    "extra_excludes",
    "no_default_excludes",
    "frontend",
    "backend",
    "single",
    "max_files",
    "proxy_prefixes",
    "noise_symbols",
    "feature_aliases",
    "menu_groups",
    "ast_timeout",
    "default_ide",
}


def _parse_toml_fallback(text: str) -> dict[str, Any]:
    """Minimal stdlib TOML subset parser for Python 3.10 (flat keys + [table] + arrays + strings/ints/bools)."""
    root: dict[str, Any] = {}
    cur: dict[str, Any] = root
    for raw_ln in text.splitlines():
        ln = raw_ln.strip()
        if not ln or ln.startswith("#"):
            continue
        sec_m = re.match(r"^\[([A-Za-z0-9_.-]+)\]\s*(?:#.*)?$", ln)
        if sec_m:
            sec = sec_m.group(1)
            sub = root.setdefault(sec, {})
            if isinstance(sub, dict):
                cur = sub
            continue
        kv_m = re.match(r"^([A-Za-z0-9_-]+)\s*=\s*(.+)$", ln)
        if not kv_m:
            continue
        key, val_s = kv_m.group(1), kv_m.group(2).strip()
        # Strip inline comment outside quotes
        if not (val_s.startswith('"') or val_s.startswith("'") or val_s.startswith("[")):
            val_s = val_s.split("#", 1)[0].strip()
        if val_s in ("true", "false"):
            cur[key] = val_s == "true"
        elif re.fullmatch(r"-?\d+", val_s):
            cur[key] = int(val_s)
        elif (val_s.startswith('"') and val_s.endswith('"')) or (val_s.startswith("'") and val_s.endswith("'")):
            cur[key] = val_s[1:-1]
        elif val_s.startswith("[") and val_s.endswith("]"):
            cur[key] = [m.group(1) or m.group(2) for m in re.finditer(r'"([^"]*)"|\'([^\']*)\'', val_s)]
    return root


def _parse_config_file(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    """Parse a JSON or TOML configuration file safely."""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        return None, f"cannot read config {path}: {exc}"

    if path.suffix.lower() == ".toml":
        if _tomllib is not None:
            try:
                parsed = _tomllib.loads(raw)
            except Exception as exc:
                return None, f"invalid TOML in {path.name}: {exc}"
        else:
            parsed = _parse_toml_fallback(raw)
    else:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            return None, f"invalid JSON in {path.name}: {exc}"

    if not isinstance(parsed, dict):
        return None, f"config root in {path.name} must be an object/table"
    return parsed, None


def discover_config_path(repo: Path, explicit: str | Path | None = None) -> Path | None:
    """Locate the project config file following precedence: explicit > .codemap.json > .codemap.toml > .codemap/config.json."""
    if explicit:
        p = Path(explicit)
        if not p.is_absolute():
            p = (repo / p).resolve()
        return p
    for rel in CONFIG_FILENAMES:
        cand = repo / rel
        if cand.is_file():
            return cand
    return None


def resolve_safe_repo_path(repo: Path, raw_path: str) -> tuple[Path | None, str | None]:
    """Resolve a frontend/backend path from config, rejecting control chars and escaping above workspace parent."""
    val = (raw_path or "").strip()
    if not val:
        return None, None
    if any(ord(ch) < 32 for ch in val):
        return None, f"path contains control characters: {raw_path!r}"
    p = Path(val)
    resolved = p.resolve() if p.is_absolute() else (repo / p).resolve()
    # Allow either inside repo or as a sibling under repo.parent (common FE/BE layout)
    workspace_anchor = repo.resolve().parent if repo.resolve().parent != repo.resolve() else repo.resolve()
    if not p.is_absolute():
        try:
            resolved.relative_to(workspace_anchor)
        except ValueError:
            return None, f"relative config path escapes workspace parent: {raw_path!r}"
    return resolved, None


def validate_config(raw: dict[str, Any], repo: Path | None = None) -> tuple[list[str], list[str]]:
    """Validate parsed project config and return (errors, warnings)."""
    errors: list[str] = []
    warnings: list[str] = []

    for key in sorted(raw.keys()):
        if key not in ALLOWED_CONFIG_KEYS:
            warnings.append(f"unknown config key {key!r} (ignored)")

    for list_key in ("excludes", "extra_excludes", "proxy_prefixes", "noise_symbols"):
        if list_key in raw:
            val = raw[list_key]
            if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
                errors.append(f"{list_key!r} must be a list of strings")

    for bool_key in ("no_default_excludes", "single"):
        if bool_key in raw and not isinstance(raw[bool_key], bool):
            errors.append(f"{bool_key!r} must be a boolean")

    for int_key in ("max_files", "ast_timeout"):
        if int_key in raw:
            v = raw[int_key]
            if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                errors.append(f"{int_key!r} must be a non-negative integer")

    for map_key in ("feature_aliases", "menu_groups"):
        if map_key in raw:
            val = raw[map_key]
            if not isinstance(val, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in val.items()):
                errors.append(f"{map_key!r} must be a string->string mapping")

    if "default_ide" in raw:
        ide = str(raw["default_ide"] or "").strip().lower()
        if ide and ide not in VALID_IDES:
            warnings.append(f"unknown default_ide {ide!r}; expected one of {', '.join(sorted(VALID_IDES))}")

    for path_key in ("frontend", "backend"):
        if path_key in raw:
            v = raw[path_key]
            if not isinstance(v, str):
                errors.append(f"{path_key!r} must be a path string")
            elif repo is not None and v.strip():
                _, err = resolve_safe_repo_path(repo, v)
                if err:
                    errors.append(f"{path_key}: {err}")

    return errors, warnings


def load_project_config(
    repo: Path,
    explicit: str | Path | None = None,
) -> dict[str, Any]:
    """Load and normalize per-project configuration for `repo`.

    Always returns a normalized dict with keys:
      path, found, raw, errors, warnings, excludes, extra_excludes, no_default_excludes,
      frontend, backend, single, max_files, proxy_prefixes, noise_symbols,
      feature_aliases, menu_groups, ast_timeout, default_ide
    """
    cfg_path = discover_config_path(repo, explicit)
    normalized: dict[str, Any] = {
        "path": str(cfg_path) if cfg_path else "",
        "found": False,
        "raw": {},
        "errors": [],
        "warnings": [],
        "excludes": [],
        "extra_excludes": [],
        "no_default_excludes": False,
        "frontend": "",
        "backend": "",
        "single": False,
        "max_files": None,
        "proxy_prefixes": [],
        "noise_symbols": [],
        "feature_aliases": {},
        "menu_groups": {},
        "ast_timeout": None,
        "default_ide": "",
    }
    if cfg_path is None:
        return normalized
    if not cfg_path.is_file():
        if explicit:
            normalized["errors"].append(f"specified config file not found: {cfg_path}")
        return normalized

    parsed, parse_err = _parse_config_file(cfg_path)
    normalized["found"] = True
    if parse_err or parsed is None:
        normalized["errors"].append(parse_err or "failed to parse config")
        return normalized

    normalized["raw"] = parsed
    errs, warns = validate_config(parsed, repo=repo)
    normalized["errors"].extend(errs)
    normalized["warnings"].extend(warns)

    if isinstance(parsed.get("excludes"), list):
        normalized["excludes"] = [str(x) for x in parsed["excludes"] if isinstance(x, str) and x.strip()]
    if isinstance(parsed.get("extra_excludes"), list):
        normalized["extra_excludes"] = [str(x) for x in parsed["extra_excludes"] if isinstance(x, str) and x.strip()]
    if isinstance(parsed.get("no_default_excludes"), bool):
        normalized["no_default_excludes"] = parsed["no_default_excludes"]
    if isinstance(parsed.get("single"), bool):
        normalized["single"] = parsed["single"]
    if isinstance(parsed.get("max_files"), int) and not isinstance(parsed.get("max_files"), bool) and parsed["max_files"] > 0:
        normalized["max_files"] = parsed["max_files"]
    if isinstance(parsed.get("ast_timeout"), int) and not isinstance(parsed.get("ast_timeout"), bool) and parsed["ast_timeout"] >= 0:
        normalized["ast_timeout"] = parsed["ast_timeout"]

    if isinstance(parsed.get("proxy_prefixes"), list):
        pfxs: list[str] = []
        for raw_p in parsed["proxy_prefixes"]:
            if isinstance(raw_p, str) and raw_p.strip():
                p_clean = "/" + raw_p.strip().strip("/")
                if p_clean != "/" and p_clean not in pfxs:
                    pfxs.append(p_clean)
        normalized["proxy_prefixes"] = pfxs

    if isinstance(parsed.get("noise_symbols"), list):
        normalized["noise_symbols"] = [str(x).strip() for x in parsed["noise_symbols"] if isinstance(x, str) and x.strip()]

    if isinstance(parsed.get("feature_aliases"), dict):
        normalized["feature_aliases"] = {
            str(k).strip().lower(): str(v).strip().lower()
            for k, v in parsed["feature_aliases"].items()
            if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip()
        }

    if isinstance(parsed.get("menu_groups"), dict):
        normalized["menu_groups"] = {
            str(k).strip().lower(): str(v).strip()
            for k, v in parsed["menu_groups"].items()
            if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip()
        }

    ide = str(parsed.get("default_ide") or "").strip().lower()
    if ide in VALID_IDES:
        normalized["default_ide"] = ide

    for pkey in ("frontend", "backend"):
        raw_v = parsed.get(pkey)
        if isinstance(raw_v, str) and raw_v.strip():
            resolved, perr = resolve_safe_repo_path(repo, raw_v)
            if not perr and resolved is not None:
                normalized[pkey] = str(resolved)

    return normalized


def generate_starter_config(
    repo: Path,
    *,
    frontend: Path | None = None,
    backend: Path | None = None,
) -> dict[str, Any]:
    """Generate a clean, well-structured starter `.codemap.json` dictionary for `repo`."""
    repo_res = repo.resolve()

    def _rel_or_abs(target: Path | None) -> str:
        if target is None:
            return ""
        t_res = target.resolve()
        try:
            return t_res.relative_to(repo_res).as_posix() or "."
        except ValueError:
            try:
                rel_parent = t_res.relative_to(repo_res.parent).as_posix()
                return f"../{rel_parent}"
            except ValueError:
                return str(t_res)

    cfg: dict[str, Any] = {
        "extra_excludes": ["**/generated/**", "**/__generated__/**"],
        "max_files": 40,
        "proxy_prefixes": [],
        "noise_symbols": [],
        "feature_aliases": {},
        "menu_groups": {},
        "default_ide": "auto",
    }
    fe_str = _rel_or_abs(frontend)
    be_str = _rel_or_abs(backend)
    if fe_str:
        cfg["frontend"] = fe_str
    if be_str:
        cfg["backend"] = be_str
    return cfg
