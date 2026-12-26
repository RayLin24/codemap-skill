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
VALID_TABLE_OPS = {"R", "W", "R/W", "W/R"}

_CODE_LEAK_RE = re.compile(
    r"(?:(?<![A-Za-z0-9_])/[a-zA-Z0-9_-]+/[a-zA-Z0-9_/{}-]+"
    r"|\b[a-zA-Z0-9_-]+\.(?:py|ts|tsx|js|jsx|vue|java|kt|go|rs|rb|php|cs|sql)\b"
    r"|\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\(\))"
)
_PLACEHOLDER_RE = re.compile(r"(?:\bTODO\s*[:：]|\bFIXME\s*[:：]?|\bTBD\b)", re.IGNORECASE)
_SEQ_ARROW_RE = re.compile(r"(?:-->>|->>|-->|->|--x|-x)")
_SEQ_BLOCK_OPEN_RE = re.compile(r"^\s*(?:alt|opt|loop|par|critical|break|rect)\b")
_SEQ_BLOCK_END_RE = re.compile(r"^\s*end\b")
_SENTENCE_SPLIT_RE = re.compile(r"[。？！；.!?;:\n]+")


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


def _file_info(path: Path, cache: dict[Path, tuple[int, str]]) -> tuple[int, str]:
    if path not in cache:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            cache[path] = (len(text.splitlines()), text)
        except OSError:
            cache[path] = (-1, "")
    return cache[path]


def _symbol_exists_in_text(symbol: str, text: str) -> bool:
    """Check whether a cited symbol identifier appears in the referenced source file."""
    cleaned = symbol.strip().rstrip("()").lstrip(".")
    if not cleaned:
        return True
    if cleaned in text:
        return True
    tokens = [p for p in re.split(r"[.:\s/]+", cleaned) if p and re.match(r"^[A-Za-z_][A-Za-z0-9_$]*$", p)]
    if not tokens:
        return True
    target = tokens[-1]
    return bool(re.search(rf"(?<![A-Za-z0-9_]){re.escape(target)}(?![A-Za-z0-9_])", text))


def _check_code_ref(
    ref: Any,
    fname: str,
    field: str,
    roots: tuple[Path | None, Path | None, Path | None],
    file_cache: dict[Path, tuple[int, str]],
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
            total, _ = _file_info(resolved, file_cache)
            if total >= 0 and line_int > total:
                issues.append(
                    _issue(
                        "error",
                        fname,
                        f"{field}.line",
                        f"line {line_int} exceeds file length ({total} lines) in {rel_file}",
                    )
                )

    raw_sym = ref.get("symbol")
    if resolved is not None and isinstance(raw_sym, str) and raw_sym.strip():
        total, content = _file_info(resolved, file_cache)
        if total >= 0 and not _symbol_exists_in_text(raw_sym, content):
            issues.append(
                _issue(
                    "warning",
                    fname,
                    f"{field}.symbol",
                    f"symbol {raw_sym!r} not found in {rel_file}",
                )
            )


def _check_code_field(
    code: Any,
    fname: str,
    field: str,
    roots: tuple[Path | None, Path | None, Path | None],
    file_cache: dict[Path, tuple[int, str]],
    issues: list[dict[str, str]],
) -> None:
    if code is None or code == []:
        return
    if isinstance(code, dict):
        _check_code_ref(code, fname, field, roots, file_cache, issues)
    elif isinstance(code, list):
        for idx, item in enumerate(code):
            _check_code_ref(item, fname, f"{field}[{idx}]", roots, file_cache, issues)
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


def _check_placeholder(text: Any, fname: str, field: str, issues: list[dict[str, str]]) -> None:
    if not isinstance(text, str) or not text.strip():
        return
    m = _PLACEHOLDER_RE.search(text)
    if m:
        issues.append(
            _issue(
                "warning",
                fname,
                field,
                f"unresolved placeholder {m.group(0)!r} found in non-draft narrative",
            )
        )


def _check_long_sentence(
    text: Any,
    fname: str,
    field: str,
    issues: list[dict[str, str]],
    *,
    max_len: int = 100,
) -> None:
    """Warn on overly long unbroken prose clauses (>100 chars) in non-draft narratives (#56)."""
    if not isinstance(text, str) or len(text.strip()) <= max_len:
        return
    longest = max((len(seg.strip()) for seg in _SENTENCE_SPLIT_RE.split(text) if seg.strip()), default=0)
    if longest > max_len:
        issues.append(
            _issue(
                "warning",
                fname,
                field,
                f"overly long unbroken sentence ({longest} chars > {max_len}); split into concise short sentences",
            )
        )


def _check_sequence_blocks(seq: str) -> str | None:
    """Check balanced alt/opt/loop/par/critical/break/rect vs end blocks in sequenceDiagram (#53)."""
    depth = 0
    for raw_ln in seq.splitlines():
        ln = raw_ln.strip()
        if not ln or ln.startswith("%%"):
            continue
        if _SEQ_BLOCK_OPEN_RE.match(ln):
            depth += 1
        elif _SEQ_BLOCK_END_RE.match(ln):
            depth -= 1
            if depth < 0:
                return "sequence_mermaid has an unmatched 'end' without opening alt/opt/loop/par block"
    if depth > 0:
        return f"sequence_mermaid has {depth} unclosed block(s) missing 'end'"
    return None


def _validate_flow_nodes(
    nodes: Any,
    fname: str,
    prefix: str,
    roots: tuple[Path | None, Path | None, Path | None],
    file_cache: dict[Path, tuple[int, str]],
    issues: list[dict[str, str]],
    *,
    is_draft: bool = False,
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
        if not isinstance(kind, str) or kind not in VALID_FLOW_KINDS:
            issues.append(
                _issue("error", fname, f"{at}.kind", f"invalid flow kind {kind!r}; expected step/decision/loop")
            )
            continue

        actor = node.get("actor")
        if actor is not None and actor != "" and (not isinstance(actor, str) or actor not in VALID_ACTORS):
            issues.append(
                _issue("warning", fname, f"{at}.actor", f"unknown actor {actor!r}; expected user/system/ai/external")
            )

        if kind == "loop":
            if not node.get("title"):
                issues.append(_issue("warning", fname, f"{at}.title", "loop node should have a descriptive 'title'"))
            inner = node.get("steps")
            if not isinstance(inner, list) or not inner:
                issues.append(_issue("warning", fname, f"{at}.steps", "loop node should contain non-empty 'steps'"))
            else:
                _validate_flow_nodes(inner, fname, f"{at}.steps", roots, file_cache, issues, is_draft=is_draft)
            _check_prose_leak(node.get("desc"), fname, f"{at}.desc", issues)
            if not is_draft:
                for key in ("title", "desc"):
                    _check_placeholder(node.get(key), fname, f"{at}.{key}", issues)
                _check_long_sentence(node.get("desc"), fname, f"{at}.desc", issues)
            _check_code_field(node.get("code"), fname, f"{at}.code", roots, file_cache, issues)
        elif kind == "decision":
            q = node.get("question") or node.get("title")
            if not isinstance(q, str) or not q.strip():
                issues.append(_issue("error", fname, f"{at}.question", "decision node requires 'question'"))
            if not node.get("yes") and not node.get("no"):
                issues.append(_issue("warning", fname, at, "decision node should provide 'yes' and/or 'no' branches"))
            for key in ("question", "desc", "yes", "no", "why"):
                _check_prose_leak(node.get(key), fname, f"{at}.{key}", issues)
                if not is_draft:
                    _check_placeholder(node.get(key), fname, f"{at}.{key}", issues)
            if not is_draft:
                _check_long_sentence(node.get("desc"), fname, f"{at}.desc", issues)
            _check_code_field(node.get("code"), fname, f"{at}.code", roots, file_cache, issues)
        else:
            if not isinstance(node.get("title"), str) or not node["title"].strip():
                issues.append(_issue("error", fname, f"{at}.title", "step node requires non-empty 'title'"))
            for key in ("title", "desc", "why"):
                _check_prose_leak(node.get(key), fname, f"{at}.{key}", issues)
                if not is_draft:
                    _check_placeholder(node.get(key), fname, f"{at}.{key}", issues)
            if not is_draft:
                _check_long_sentence(node.get("desc"), fname, f"{at}.desc", issues)
            _check_code_field(node.get("code"), fname, f"{at}.code", roots, file_cache, issues)


def _validate_overview(data: Any, issues: list[dict[str, str]]) -> None:
    fname = "_overview.json"
    if not isinstance(data, dict):
        issues.append(_issue("error", fname, "$", "root must be a JSON object"))
        return
    is_draft = data.get("_draft") is True
    if is_draft:
        issues.append(_issue("warning", fname, "_draft", "file is still a generated scaffold draft; replace TODOs and remove '_draft'"))
    if not isinstance(data.get("title"), str) or not data["title"].strip():
        issues.append(_issue("warning", fname, "title", "recommended non-empty 'title'"))
    elif not is_draft:
        _check_placeholder(data.get("title"), fname, "title", issues)
    if not isinstance(data.get("summary"), str) or not data["summary"].strip():
        issues.append(_issue("warning", fname, "summary", "recommended non-empty 'summary'"))
    elif not is_draft:
        _check_placeholder(data.get("summary"), fname, "summary", issues)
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
    file_cache: dict[Path, tuple[int, str]],
    issues: list[dict[str, str]],
    *,
    feature_meta: dict[str, Any] | None = None,
) -> None:
    if not isinstance(data, dict):
        issues.append(_issue("error", fname, "$", "root must be a JSON object"))
        return
    is_draft = data.get("_draft") is True
    if is_draft:
        issues.append(_issue("warning", fname, "_draft", "file is still a generated scaffold draft; replace TODOs and remove '_draft'"))

    if not isinstance(data.get("zh_name"), str) or not data["zh_name"].strip():
        issues.append(_issue("error", fname, "zh_name", "missing non-empty 'zh_name'"))

    one_liner = data.get("one_liner")
    if not isinstance(one_liner, str) or not one_liner.strip():
        issues.append(_issue("warning", fname, "one_liner", "missing 'one_liner' summary"))
    else:
        if len(one_liner.strip()) > 120:
            issues.append(
                _issue("warning", fname, "one_liner", f"one_liner is {len(one_liner.strip())} chars (> 120); keep it concise")
            )
        _check_prose_leak(one_liner, fname, "one_liner", issues)
        if not is_draft:
            _check_placeholder(one_liner, fname, "one_liner", issues)
            _check_long_sentence(one_liner, fname, "one_liner", issues)

    if not is_draft:
        _check_placeholder(data.get("summary"), fname, "summary", issues)

    tldr = data.get("tldr")
    if tldr is not None:
        if not isinstance(tldr, list):
            issues.append(_issue("error", fname, "tldr", "must be a list of strings or {k, v} objects"))
        else:
            if len(tldr) < 3:
                issues.append(
                    _issue("warning", fname, "tldr", f"tldr has {len(tldr)} item(s); recommended at least 3 key takeaways")
                )
            for idx, item in enumerate(tldr):
                if isinstance(item, str):
                    if not item.strip():
                        issues.append(_issue("warning", fname, f"tldr[{idx}]", "empty tldr string"))
                    _check_prose_leak(item, fname, f"tldr[{idx}]", issues)
                    if not is_draft:
                        _check_placeholder(item, fname, f"tldr[{idx}]", issues)
                elif isinstance(item, dict):
                    val = item.get("v")
                    if not isinstance(val, str) or not val.strip():
                        issues.append(_issue("warning", fname, f"tldr[{idx}].v", "tldr object missing non-empty 'v'"))
                    _check_prose_leak(val, fname, f"tldr[{idx}].v", issues)
                    if not is_draft:
                        _check_placeholder(val, fname, f"tldr[{idx}].v", issues)
                else:
                    issues.append(_issue("error", fname, f"tldr[{idx}]", "must be a string or object"))

    for prose_key in ("example", "story"):
        val = data.get(prose_key)
        if val is not None:
            _check_prose_leak(val, fname, prose_key, issues)
            if not is_draft:
                _check_placeholder(val, fname, prose_key, issues)
                _check_long_sentence(val, fname, prose_key, issues)

    if "flow" in data and data["flow"] is not None:
        _validate_flow_nodes(data["flow"], fname, "flow", roots, file_cache, issues, is_draft=is_draft)
    elif not data.get("story") and not data.get("key_steps"):
        issues.append(_issue("warning", fname, "flow", "narrative has neither 'flow', 'story', nor 'key_steps'"))

    legacy_rules = data.get("business_rules")
    if legacy_rules is not None:
        if not isinstance(legacy_rules, list) or not all(isinstance(x, str) for x in legacy_rules):
            issues.append(_issue("error", fname, "business_rules", "legacy 'business_rules' must be a list of strings"))

    for bucket in ("rules", "pitfalls"):
        items = data.get(bucket)
        if items is None:
            continue
        if not isinstance(items, list):
            issues.append(_issue("error", fname, bucket, "must be a list"))
            continue
        seen_titles: set[str] = set()
        for idx, item in enumerate(items):
            if isinstance(item, str):
                _check_prose_leak(item, fname, f"{bucket}[{idx}]", issues)
                if not is_draft:
                    _check_long_sentence(item, fname, f"{bucket}[{idx}]", issues)
                continue
            if not isinstance(item, dict):
                issues.append(_issue("error", fname, f"{bucket}[{idx}]", "must be a string or object"))
                continue
            title = item.get("title")
            if isinstance(title, str) and title.strip():
                norm_title = title.strip().lower()
                if norm_title in seen_titles:
                    issues.append(_issue("warning", fname, f"{bucket}[{idx}].title", f"duplicate {bucket[:-1]} title {title!r}"))
                seen_titles.add(norm_title)
                _check_prose_leak(title, fname, f"{bucket}[{idx}].title", issues)
            desc = item.get("desc")
            if not isinstance(desc, str) or not desc.strip():
                issues.append(_issue("warning", fname, f"{bucket}[{idx}].desc", f"{bucket[:-1]} item missing non-empty 'desc'"))
            else:
                _check_prose_leak(desc, fname, f"{bucket}[{idx}].desc", issues)
                if not is_draft:
                    _check_placeholder(desc, fname, f"{bucket}[{idx}].desc", issues)
                    _check_long_sentence(desc, fname, f"{bucket}[{idx}].desc", issues)
            _check_code_field(item.get("code"), fname, f"{bucket}[{idx}].code", roots, file_cache, issues)

    glossary = data.get("glossary")
    if glossary is not None:
        if not isinstance(glossary, list):
            issues.append(_issue("error", fname, "glossary", "must be a list"))
        else:
            seen_terms: set[str] = set()
            for idx, item in enumerate(glossary):
                if not isinstance(item, dict) or not item.get("term") or not item.get("plain"):
                    issues.append(_issue("warning", fname, f"glossary[{idx}]", "each glossary item needs 'term' and 'plain'"))
                    continue
                term_s = str(item["term"]).strip()
                plain_s = str(item["plain"]).strip()
                norm_term = term_s.lower()
                if norm_term in seen_terms:
                    issues.append(_issue("warning", fname, f"glossary[{idx}].term", f"duplicate glossary term {term_s!r}"))
                seen_terms.add(norm_term)
                if plain_s.lower() == norm_term:
                    issues.append(_issue("warning", fname, f"glossary[{idx}].plain", f"glossary explanation repeats term {term_s!r}"))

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
                if layer is not None and layer != "":
                    if not isinstance(layer, str) or layer not in VALID_LAYERS:
                        issues.append(
                            _issue("warning", fname, f"{at}.layer", f"unknown layer {layer!r}; expected one of {sorted(VALID_LAYERS)}")
                        )
                elif not is_draft:
                    issues.append(_issue("warning", fname, f"{at}.layer", "key_step missing 'layer'"))
                if st.get("file"):
                    _check_code_ref(st, fname, at, roots, file_cache, issues)

    seq = data.get("sequence_mermaid")
    if seq is not None:
        if not isinstance(seq, str):
            issues.append(_issue("error", fname, "sequence_mermaid", "must be a string"))
        elif seq.strip():
            if not seq.lstrip().startswith("sequenceDiagram"):
                issues.append(_issue("warning", fname, "sequence_mermaid", "should start with 'sequenceDiagram'"))
            else:
                if not _SEQ_ARROW_RE.search(seq):
                    issues.append(_issue("warning", fname, "sequence_mermaid", "sequence_mermaid has no message arrows (->>, ->, etc.)"))
                block_err = _check_sequence_blocks(seq)
                if block_err:
                    issues.append(_issue("warning", fname, "sequence_mermaid", block_err))

    sm = data.get("state_machine")
    if sm is not None:
        if not isinstance(sm, dict):
            issues.append(_issue("error", fname, "state_machine", "must be an object"))
        else:
            sm_states = sm.get("states")
            if sm_states is not None:
                if not isinstance(sm_states, list):
                    issues.append(_issue("error", fname, "state_machine.states", "must be a list of strings or {code, desc} objects"))
                else:
                    for idx, st_item in enumerate(sm_states):
                        if isinstance(st_item, str):
                            continue
                        if not isinstance(st_item, dict) or not st_item.get("code"):
                            issues.append(
                                _issue("warning", fname, f"state_machine.states[{idx}]", "each state entry should be a string or object with 'code'")
                            )
            sm_mmd = sm.get("mermaid")
            if isinstance(sm_mmd, str) and sm_mmd.strip():
                if not sm_mmd.lstrip().startswith("stateDiagram"):
                    issues.append(_issue("warning", fname, "state_machine.mermaid", "should start with 'stateDiagram' or 'stateDiagram-v2'"))
                else:
                    if "-->" not in sm_mmd:
                        issues.append(_issue("warning", fname, "state_machine.mermaid", "state_machine.mermaid has no '-->' state transitions"))
                    if sm_mmd.count("{") != sm_mmd.count("}"):
                        issues.append(_issue("warning", fname, "state_machine.mermaid", "state_machine.mermaid has unbalanced '{' / '}' composite state braces"))

    tables = data.get("tables")
    nar_table_names: dict[str, str] = {}
    if tables is not None:
        if not isinstance(tables, list):
            issues.append(_issue("error", fname, "tables", "must be a list"))
        else:
            for idx, tbl in enumerate(tables):
                if not isinstance(tbl, dict) or not tbl.get("name"):
                    issues.append(_issue("warning", fname, f"tables[{idx}]", "each table entry should be an object with 'name'"))
                    continue
                tname = str(tbl["name"]).strip()
                nar_table_names[tname.lower()] = tname
                ops = tbl.get("ops")
                if ops is not None and ops != "":
                    if isinstance(ops, str):
                        if ops.strip().upper() not in VALID_TABLE_OPS:
                            issues.append(
                                _issue("warning", fname, f"tables[{idx}].ops", f"invalid ops {ops!r}; expected R, W, or R/W")
                            )
                    elif isinstance(ops, list):
                        if not all(isinstance(x, str) and x.strip().upper() in {"R", "W"} for x in ops):
                            issues.append(
                                _issue("warning", fname, f"tables[{idx}].ops", f"invalid ops list {ops!r}; expected ['R']/['W']")
                            )
                    else:
                        issues.append(_issue("warning", fname, f"tables[{idx}].ops", "ops should be a string ('R', 'W', 'R/W') or list"))
                tdesc = tbl.get("desc")
                if not is_draft:
                    if not isinstance(tdesc, str) or not tdesc.strip():
                        issues.append(_issue("warning", fname, f"tables[{idx}].desc", "table entry missing plain-language 'desc'"))
                    else:
                        _check_prose_leak(tdesc, fname, f"tables[{idx}].desc", issues)
                        _check_placeholder(tdesc, fname, f"tables[{idx}].desc", issues)

    # Cross-check narrative tables against statically discovered DB tables (#55)
    static_tables = (feature_meta or {}).get("tables") or {}
    if not is_draft and isinstance(static_tables, dict) and static_tables:
        static_low = {str(t).strip().lower(): str(t).strip() for t in static_tables if str(t).strip()}
        if nar_table_names:
            missing_static = [orig for low, orig in sorted(static_low.items()) if low not in nar_table_names]
            unknown_nar = [orig for low, orig in sorted(nar_table_names.items()) if low not in static_low]
            if missing_static:
                issues.append(
                    _issue(
                        "warning",
                        fname,
                        "tables",
                        f"static DB table(s) omitted from narrative: {', '.join(missing_static)}",
                    )
                )
            if unknown_nar:
                issues.append(
                    _issue(
                        "warning",
                        fname,
                        "tables",
                        f"narrative cites table(s) not detected by static analysis: {', '.join(unknown_nar)}",
                    )
                )
        elif tables is not None:
            issues.append(
                _issue(
                    "warning",
                    fname,
                    "tables",
                    f"narrative 'tables' is empty while static analysis detected: {', '.join(sorted(static_low.values()))}",
                )
            )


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


def _compute_file_quality(errors: int, warnings: int, *, is_draft: bool = False) -> int:
    score = 100 - errors * 25 - warnings * 6 - (15 if is_draft else 0)
    return max(0, min(100, score))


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
    file_cache: dict[Path, tuple[int, str]] = {}
    issues: list[dict[str, str]] = []
    draft_files: list[str] = []
    checked_files = 0
    checked_names: list[str] = []
    present_keys: set[str] = set()

    if not nar_dir.is_dir():
        issues.append(_issue("warning", "narrative/", "$", "narrative directory does not exist"))
        return {
            "ok": True,
            "checked_files": 0,
            "expected_features": len(expected_keys),
            "missing_features": expected_keys,
            "draft_files": [],
            "error_count": 0,
            "warning_count": len(issues),
            "quality_score": 0 if expected_keys else 100,
            "summary_by_file": {"narrative/": {"errors": 0, "warnings": len(issues), "quality_score": 0}},
            "issues": issues,
        }

    ov_path = nar_dir / "_overview.json"
    if not ov_path.is_file():
        issues.append(_issue("warning", "_overview.json", "$", "overview narrative is missing"))
    else:
        checked_files += 1
        checked_names.append("_overview.json")
        try:
            ov_data = json.loads(ov_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            issues.append(_issue("error", "_overview.json", "$", f"invalid JSON: {exc}"))
        else:
            if isinstance(ov_data, dict) and ov_data.get("_draft") is True:
                draft_files.append("_overview.json")
            _validate_overview(ov_data, issues)

    for p in sorted(nar_dir.glob("*.json")):
        if p.name.startswith("_"):
            continue
        checked_files += 1
        checked_names.append(p.name)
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
        if isinstance(fdata, dict) and fdata.get("_draft") is True:
            draft_files.append(p.name)
        _validate_feature_narrative(
            fdata,
            p.name,
            roots,
            file_cache,
            issues,
            feature_meta=features_map.get(p.stem),
        )

    missing_features = [k for k in expected_keys if k not in present_keys]
    for mk in missing_features:
        issues.append(_issue("warning", f"{mk}.json", "$", f"narrative missing for feature {mk!r}"))

    draft_set = set(draft_files)
    summary_by_file: dict[str, dict[str, int]] = {}
    for fname in checked_names:
        summary_by_file.setdefault(fname, {"errors": 0, "warnings": 0, "quality_score": 100})
    for it in issues:
        bucket = summary_by_file.setdefault(it["file"], {"errors": 0, "warnings": 0, "quality_score": 100})
        if it["level"] == "error":
            bucket["errors"] += 1
        else:
            bucket["warnings"] += 1

    for fname, bucket in summary_by_file.items():
        bucket["quality_score"] = _compute_file_quality(
            bucket["errors"],
            bucket["warnings"],
            is_draft=(fname in draft_set),
        )

    if summary_by_file:
        overall_quality = round(sum(b["quality_score"] for b in summary_by_file.values()) / len(summary_by_file))
    else:
        overall_quality = 100

    error_count = sum(1 for it in issues if it["level"] == "error")
    warning_count = sum(1 for it in issues if it["level"] == "warning")
    return {
        "ok": error_count == 0,
        "checked_files": checked_files,
        "expected_features": len(expected_keys),
        "missing_features": missing_features,
        "draft_files": sorted(draft_files),
        "error_count": error_count,
        "warning_count": warning_count,
        "quality_score": overall_quality,
        "summary_by_file": summary_by_file,
        "issues": issues,
    }
