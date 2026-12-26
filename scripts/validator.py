"""Schema and source-grounding validator for .codemap/narrative/*.json files.

Catches issues that `load_narratives()` would otherwise silently ignore:
- Invalid JSON syntax in _overview.json or <feature_key>.json
- Orphan narrative files whose stem does not match any analyzed feature key
- Missing required fields or invalid enum values (actor, kind, layer, repo)
- Hallucinated code references (missing files, path traversal, or line numbers past EOF)
- Basic Mermaid header mismatches and obvious code-identifier leaks in business prose
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

VALID_ACTORS = {"user", "system", "ai", "external"}
VALID_FLOW_KINDS = {"step", "decision", "loop"}
VALID_LAYERS = {
    "frontend", "fe_api", "fe_support", "api", "service", "domain", "db", "external", "core",
}
VALID_REPOS = {"fe", "be", "frontend", "backend", "web"}

_CODE_LEAK_RE = re.compile(
    r"(?:(?<![A-Za-z0-9_])/[a-zA-Z0-9_-]+/[a-zA-Z0-9_/{}-]+"
    r"|\b[a-zA-Z0-9_-]+\.(?:py|ts|tsx|js|jsx|vue|java|kt|go|sql)\b"
    r"|\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\(\))"
)


def _issue(level: str, file: str, field: str, message: str) -> dict[str, str]:
    return {"level": level, "file": file, "field": field, "message": message}


def _repo_roots(codemap_data: dict[str, Any]) -> tuple[Path | None, Path | None, Path | None]:
    """Return (primary_repo, fe_repo, be_repo) from codemap_data."""
    if codemap_data.get("mode") == "fullstack":
        fe_raw = (codemap_data.get("frontend") or {}).get("repo")
        be_raw = (codemap_data.get("backend") or {}).get("repo")
        fe = Path(fe_raw).resolve() if fe_raw else None
        be = Path(be_raw).resolve() if be_raw else None
        return be or fe, fe, be
    raw = codemap_data.get("repo")
    primary = Path(raw).resolve() if raw else None
    role = codemap_data.get("repo_role")
    fe = primary if role == "frontend" else None
    be = primary if role != "frontend" else None
    return primary, fe, be


def _resolve_code_file(
    rel_file: str,
    repo_hint: str,
    primary: Path | None,
    fe: Path | None,
    be: Path | None,
) -> tuple[Path | None, str | None]:
    """Resolve a relative code ref safely inside known repo roots.

    Returns ``(resolved_path, error_message)``.
    """
    raw = (rel_file or "").strip().replace("\\", "/")
    if not raw:
        return None, "empty file path"
    if raw.startswith("/") or re.match(r"^[A-Za-z]:/", raw):
        return None, f"code reference should be repo-relative, got absolute path: {raw}"

    hint = (repo_hint or "").strip().lower()
    candidates: list[Path] = []
    if hint in ("be", "backend") and be:
        candidates.append(be)
    elif hint in ("fe", "web", "frontend") and fe:
        candidates.append(fe)
    else:
        for root in (be, fe, primary):
            if root and root not in candidates:
                candidates.append(root)

    if not candidates:
        return None, None

    for root in candidates:
        resolved = (root / raw).resolve()
        if not resolved.is_relative_to(root):
            return None, f"path escapes repository root: {raw}"
        if resolved.is_file():
            return resolved, None

    return None, f"referenced file does not exist: {raw}"


def _file_line_count(path: Path, cache: dict[Path, int]) -> int:
    if path not in cache:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            cache[path] = len(text.splitlines())
        except OSError:
            cache[path] = -1
    return cache[path]


def _check_code_ref(
    ref: Any,
    fname: str,
    field: str,
    roots: tuple[Path | None, Path | None, Path | None],
    line_cache: dict[Path, int],
    issues: list[dict[str, str]],
) -> None:
    if not isinstance(ref, dict):
        issues.append(_issue("error", fname, field, "code reference must be an object"))
        return

    rel_file = ref.get("file")
    if not isinstance(rel_file, str) or not rel_file.strip():
        issues.append(_issue("error", fname, f"{field}.file", "code reference missing non-empty 'file'"))
        return

    repo_hint = ref.get("repo", "")
    if repo_hint and str(repo_hint).lower() not in VALID_REPOS:
        issues.append(
            _issue("warning", fname, f"{field}.repo", f"unknown repo hint {repo_hint!r}; expected one of fe/be")
        )

    resolved, err = _resolve_code_file(rel_file, str(repo_hint or ""), *roots)
    if err:
        issues.append(_issue("error", fname, f"{field}.file", err))
        return

    line = ref.get("line")
    if line is not None and line != "":
        if isinstance(line, bool) or not isinstance(line, int):
            try:
                line_int = int(line)
            except (TypeError, ValueError):
                issues.append(_issue("error", fname, f"{field}.line", f"line must be an integer, got {line!r}"))
                return
        else:
            line_int = line

        if line_int <= 0:
            issues.append(_issue("error", fname, f"{field}.line", f"line must be >= 1, got {line_int}"))
        elif resolved is not None:
            total = _file_line_count(resolved, line_cache)
            if total >= 0 and line_int > total:
                issues.append(
                    _issue(
                        "error",
                        fname,
                        f"{field}.line",
                        f"line {line_int} exceeds file length ({total} lines) in {rel_file}",
                    )
                )


def _check_code_field(
    code: Any,
    fname: str,
    field: str,
    roots: tuple[Path | None, Path | None, Path | None],
    line_cache: dict[Path, int],
    issues: list[dict[str, str]],
) -> None:
    if code is None or code == []:
        return
    if isinstance(code, dict):
        _check_code_ref(code, fname, field, roots, line_cache, issues)
    elif isinstance(code, list):
        for idx, item in enumerate(code):
            _check_code_ref(item, fname, f"{field}[{idx}]", roots, line_cache, issues)
    else:
        issues.append(_issue("error", fname, field, "'code' must be an object or list of objects"))


def _check_prose_leak(text: Any, fname: str, field: str, issues: list[dict[str, str]]) -> None:
    if not isinstance(text, str) or not text.strip():
        return
    m = _CODE_LEAK_RE.search(text)
    if m:
        issues.append(
            _issue(
                "warning",
                fname,
                field,
                f"business prose contains code/path token {m.group(0)!r}; keep code identifiers in 'code'/'key_steps'",
            )
        )


def _validate_flow_nodes(
    nodes: Any,
    fname: str,
    prefix: str,
    roots: tuple[Path | None, Path | None, Path | None],
    line_cache: dict[Path, int],
    issues: list[dict[str, str]],
) -> None:
    if not isinstance(nodes, list):
        issues.append(_issue("error", fname, prefix, "flow must be a list"))
        return
    for idx, node in enumerate(nodes):
        at = f"{prefix}[{idx}]"
        if not isinstance(node, dict):
            issues.append(_issue("error", fname, at, "flow entry must be an object"))
            continue
        kind = node.get("kind") or "step"
        if kind not in VALID_FLOW_KINDS:
            issues.append(
                _issue("error", fname, f"{at}.kind", f"invalid flow kind {kind!r}; expected step/decision/loop")
            )
            continue

        if kind == "loop":
            if not node.get("title"):
                issues.append(_issue("warning", fname, f"{at}.title", "loop node should have a descriptive 'title'"))
            inner = node.get("steps")
            if not isinstance(inner, list) or not inner:
                issues.append(_issue("warning", fname, f"{at}.steps", "loop node should contain non-empty 'steps'"))
            else:
                _validate_flow_nodes(inner, fname, f"{at}.steps", roots, line_cache, issues)
            _check_prose_leak(node.get("desc"), fname, f"{at}.desc", issues)
            _check_code_field(node.get("code"), fname, f"{at}.code", roots, line_cache, issues)
        elif kind == "decision":
            q = node.get("question") or node.get("title")
            if not isinstance(q, str) or not q.strip():
                issues.append(_issue("error", fname, f"{at}.question", "decision node requires 'question'"))
            if not node.get("yes") and not node.get("no"):
                issues.append(_issue("warning", fname, at, "decision node should provide 'yes' and/or 'no' branches"))
            for key in ("question", "desc", "yes", "no", "why"):
                _check_prose_leak(node.get(key), fname, f"{at}.{key}", issues)
            _check_code_field(node.get("code"), fname, f"{at}.code", roots, line_cache, issues)
        else:
            if not isinstance(node.get("title"), str) or not node["title"].strip():
                issues.append(_issue("error", fname, f"{at}.title", "step node requires non-empty 'title'"))
            actor = node.get("actor")
            if actor is not None and actor != "" and actor not in VALID_ACTORS:
                issues.append(
                    _issue("warning", fname, f"{at}.actor", f"unknown actor {actor!r}; expected user/system/ai/external")
                )
            for key in ("title", "desc", "why"):
                _check_prose_leak(node.get(key), fname, f"{at}.{key}", issues)
            _check_code_field(node.get("code"), fname, f"{at}.code", roots, line_cache, issues)


def _validate_overview(data: Any, issues: list[dict[str, str]]) -> None:
    fname = "_overview.json"
    if not isinstance(data, dict):
        issues.append(_issue("error", fname, "$", "root must be a JSON object"))
        return
    if data.get("_draft") is True:
        issues.append(_issue("warning", fname, "_draft", "file is still a generated scaffold draft; replace TODOs and remove '_draft'"))
    if not isinstance(data.get("title"), str) or not data["title"].strip():
        issues.append(_issue("warning", fname, "title", "recommended non-empty 'title'"))
    if not isinstance(data.get("summary"), str) or not data["summary"].strip():
        issues.append(_issue("warning", fname, "summary", "recommended non-empty 'summary'"))
    ts = data.get("tech_stack")
    if ts is not None and (not isinstance(ts, list) or not all(isinstance(x, str) for x in ts)):
        issues.append(_issue("error", fname, "tech_stack", "must be a list of strings"))
    ld = data.get("layer_descriptions")
    if ld is not None and (not isinstance(ld, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in ld.items())):
        issues.append(_issue("error", fname, "layer_descriptions", "must be an object mapping layer names to strings"))
    findings = data.get("findings")
    if findings is not None:
        if not isinstance(findings, list):
            issues.append(_issue("error", fname, "findings", "must be a list"))
        else:
            for idx, item in enumerate(findings):
                if not isinstance(item, (str, dict)):
                    issues.append(_issue("error", fname, f"findings[{idx}]", "must be a string or {title, detail} object"))


def _validate_feature_narrative(
    data: Any,
    fname: str,
    roots: tuple[Path | None, Path | None, Path | None],
    line_cache: dict[Path, int],
    issues: list[dict[str, str]],
) -> None:
    if not isinstance(data, dict):
        issues.append(_issue("error", fname, "$", "root must be a JSON object"))
        return
    if data.get("_draft") is True:
        issues.append(_issue("warning", fname, "_draft", "file is still a generated scaffold draft; replace TODOs and remove '_draft'"))

    if not isinstance(data.get("zh_name"), str) or not data["zh_name"].strip():
        issues.append(_issue("error", fname, "zh_name", "missing non-empty 'zh_name'"))

    one_liner = data.get("one_liner")
    if not isinstance(one_liner, str) or not one_liner.strip():
        issues.append(_issue("warning", fname, "one_liner", "missing 'one_liner' summary"))
    else:
        _check_prose_leak(one_liner, fname, "one_liner", issues)

    tldr = data.get("tldr")
    if tldr is not None:
        if not isinstance(tldr, list):
            issues.append(_issue("error", fname, "tldr", "must be a list of strings or {k, v} objects"))
        else:
            for idx, item in enumerate(tldr):
                if isinstance(item, str):
                    _check_prose_leak(item, fname, f"tldr[{idx}]", issues)
                elif isinstance(item, dict):
                    _check_prose_leak(item.get("v"), fname, f"tldr[{idx}].v", issues)
                else:
                    issues.append(_issue("error", fname, f"tldr[{idx}]", "must be a string or object"))

    if "flow" in data and data["flow"] is not None:
        _validate_flow_nodes(data["flow"], fname, "flow", roots, line_cache, issues)
    elif not data.get("story") and not data.get("key_steps"):
        issues.append(_issue("warning", fname, "flow", "narrative has neither 'flow', 'story', nor 'key_steps'"))

    for bucket in ("rules", "pitfalls"):
        items = data.get(bucket)
        if items is None:
            continue
        if not isinstance(items, list):
            issues.append(_issue("error", fname, bucket, "must be a list"))
            continue
        for idx, item in enumerate(items):
            if isinstance(item, str):
                continue
            if not isinstance(item, dict):
                issues.append(_issue("error", fname, f"{bucket}[{idx}]", "must be a string or object"))
                continue
            _check_prose_leak(item.get("desc"), fname, f"{bucket}[{idx}].desc", issues)
            _check_code_field(item.get("code"), fname, f"{bucket}[{idx}].code", roots, line_cache, issues)

    glossary = data.get("glossary")
    if glossary is not None:
        if not isinstance(glossary, list):
            issues.append(_issue("error", fname, "glossary", "must be a list"))
        else:
            for idx, item in enumerate(glossary):
                if not isinstance(item, dict) or not item.get("term") or not item.get("plain"):
                    issues.append(_issue("warning", fname, f"glossary[{idx}]", "each glossary item needs 'term' and 'plain'"))

    key_steps = data.get("key_steps")
    if key_steps is not None:
        if not isinstance(key_steps, list):
            issues.append(_issue("error", fname, "key_steps", "must be a list"))
        else:
            for idx, st in enumerate(key_steps):
                at = f"key_steps[{idx}]"
                if not isinstance(st, dict):
                    issues.append(_issue("error", fname, at, "each key_step must be an object"))
                    continue
                layer = st.get("layer")
                if layer and layer not in VALID_LAYERS:
                    issues.append(
                        _issue("warning", fname, f"{at}.layer", f"unknown layer {layer!r}; expected one of {sorted(VALID_LAYERS)}")
                    )
                if st.get("file"):
                    _check_code_ref(st, fname, at, roots, line_cache, issues)

    seq = data.get("sequence_mermaid")
    if seq is not None:
        if not isinstance(seq, str):
            issues.append(_issue("error", fname, "sequence_mermaid", "must be a string"))
        elif seq.strip() and not seq.lstrip().startswith("sequenceDiagram"):
            issues.append(_issue("warning", fname, "sequence_mermaid", "should start with 'sequenceDiagram'"))

    sm = data.get("state_machine")
    if sm is not None:
        if not isinstance(sm, dict):
            issues.append(_issue("error", fname, "state_machine", "must be an object"))
        else:
            sm_mmd = sm.get("mermaid")
            if isinstance(sm_mmd, str) and sm_mmd.strip() and not sm_mmd.lstrip().startswith("stateDiagram"):
                issues.append(_issue("warning", fname, "state_machine.mermaid", "should start with 'stateDiagram' or 'stateDiagram-v2'"))

    tables = data.get("tables")
    if tables is not None:
        if not isinstance(tables, list):
            issues.append(_issue("error", fname, "tables", "must be a list"))
        else:
            for idx, tbl in enumerate(tables):
                if not isinstance(tbl, dict) or not tbl.get("name"):
                    issues.append(_issue("warning", fname, f"tables[{idx}]", "each table entry should be an object with 'name'"))


def inspect_narrative_files(out_dir: Path, expected_features: list[str]) -> dict[str, list[str]]:
    """Lightweight scan for corrupt JSON, orphan, and draft narrative files (used by `status`)."""
    nar_dir = out_dir / "narrative"
    invalid: list[str] = []
    orphans: list[str] = []
    drafts: list[str] = []
    expected_set = set(expected_features)
    if not nar_dir.is_dir():
        return {"invalid": invalid, "orphans": orphans, "drafts": drafts}
    for p in sorted(nar_dir.glob("*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            invalid.append(p.name)
            continue
        if not isinstance(data, dict):
            invalid.append(p.name)
            continue
        if data.get("_draft") is True:
            drafts.append(p.name)
        if not p.name.startswith("_") and p.stem not in expected_set:
            orphans.append(p.name)
    return {"invalid": invalid, "orphans": orphans, "drafts": drafts}


def validate_codemap(out_dir: Path, codemap_data: dict[str, Any]) -> dict[str, Any]:
    """Validate all narratives in `out_dir/narrative/` against schema and source files."""
    nar_dir = out_dir / "narrative"
    features_map = (
        codemap_data.get("unified_features")
        if codemap_data.get("mode") == "fullstack"
        else codemap_data.get("features")
    ) or {}
    expected_keys = list(features_map.keys())
    expected_set = set(expected_keys)
    roots = _repo_roots(codemap_data)
    line_cache: dict[Path, int] = {}
    issues: list[dict[str, str]] = []
    checked_files = 0
    present_keys: set[str] = set()

    if not nar_dir.is_dir():
        issues.append(_issue("warning", "narrative/", "$", "narrative directory does not exist"))
        return {
            "ok": True,
            "checked_files": 0,
            "expected_features": len(expected_keys),
            "missing_features": expected_keys,
            "error_count": 0,
            "warning_count": len(issues),
            "issues": issues,
        }

    ov_path = nar_dir / "_overview.json"
    if not ov_path.is_file():
        issues.append(_issue("warning", "_overview.json", "$", "overview narrative is missing"))
    else:
        checked_files += 1
        try:
            ov_data = json.loads(ov_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            issues.append(_issue("error", "_overview.json", "$", f"invalid JSON: {exc}"))
        else:
            _validate_overview(ov_data, issues)

    for p in sorted(nar_dir.glob("*.json")):
        if p.name.startswith("_"):
            continue
        checked_files += 1
        if p.stem not in expected_set:
            issues.append(
                _issue(
                    "warning",
                    p.name,
                    "$",
                    f"orphan narrative: feature key {p.stem!r} not in analyzed features ({', '.join(expected_keys[:10]) or 'none'})",
                )
            )
        else:
            present_keys.add(p.stem)
        try:
            fdata = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            issues.append(_issue("error", p.name, "$", f"invalid JSON: {exc}"))
            continue
        _validate_feature_narrative(fdata, p.name, roots, line_cache, issues)

    missing_features = [k for k in expected_keys if k not in present_keys]
    for mk in missing_features:
        issues.append(_issue("warning", f"{mk}.json", "$", f"narrative missing for feature {mk!r}"))

    error_count = sum(1 for it in issues if it["level"] == "error")
    warning_count = sum(1 for it in issues if it["level"] == "warning")
    return {
        "ok": error_count == 0,
        "checked_files": checked_files,
        "expected_features": len(expected_keys),
        "missing_features": missing_features,
        "error_count": error_count,
        "warning_count": warning_count,
        "issues": issues,
    }
