"""Renderers for codemap outputs:
- MODULES.skeleton.md (structured worklist with pre-computed call trees & DB tables)
- MODULES.md (beginner-friendly master guide compiled from codemap.json + narrative/*.json)
- flows/<feature_key>.md (per-module deep-dive Markdown with Mermaid sequence & state diagrams)
- codemap.html (zero-dependency interactive product manual & call-chain explorer)
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from pathlib import Path
from typing import Any

TEMPLATE_PATH = Path(__file__).resolve().parent.parent / "templates" / "viewer_template.html"


def mermaid_id(name: str) -> str:
    """Build a valid, collision-resistant Mermaid node identifier."""
    raw = str(name or "")
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", raw).strip("_")
    if cleaned and cleaned[0].isdigit():
        cleaned = f"n_{cleaned}"
    if cleaned.lower() == "end":
        cleaned = "end_node"
    # When non-ASCII or punctuation was collapsed (e.g. "前端_src/api" vs "后端_src/api"),
    # append a short deterministic hash so distinct labels never merge into one node.
    if cleaned != raw or not cleaned:
        digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:6]
        return f"{cleaned}_{digest}" if cleaned else f"n_{digest}"
    return cleaned


def _mermaid_label(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "").replace('"', "'")).strip()


def _md_cell(text: Any) -> str:
    return re.sub(r"\r?\n+", " ", str(text or "")).replace("|", "\\|").strip()


def _md_code(text: Any) -> str:
    """Safely wrap text in a Markdown inline code span, escaping backticks and newlines."""
    s = re.sub(r"\r?\n+", " ", str(text or "")).strip()
    if "`" not in s:
        return f"`{s}`"
    runs = re.findall(r"`+", s)
    fence = "`" * (max(len(r) for r in runs) + 1)
    pad = " " if (s.startswith("`") or s.endswith("`")) else ""
    return f"{fence}{pad}{s}{pad}{fence}"


def _strip_tldr_prefix(key: str, value: str) -> str:
    text = str(value or "").strip()
    for sep in ("：", ":"):
        prefix = f"{key}{sep}"
        if text.startswith(prefix):
            return text[len(prefix) :].strip()
    return text


def format_tree_lines(tree: dict[str, Any] | None, *, max_lines: int = 18, hide_noise: bool = True) -> list[str]:
    if not tree:
        return []
    lines: list[str] = []

    def walk(node: dict[str, Any], prefix: str, is_last: bool, is_root: bool) -> None:
        if len(lines) >= max_lines:
            return
        if hide_noise and node.get("folded"):
            return
        branch = "" if is_root else ("└─▶ " if is_last else "├─▶ ")
        loc = f"{node['file']}:{node['line']}" if node.get("line") else node.get("file", "")
        tags = []
        if node.get("relation") == "implements_bridge":
            tags.append("Impl穿透")
        elif node.get("relation") == "depends":
            tags.append("Depends")
        for tbl, ops in (node.get("tables") or {}).items():
            tags.append(f"DB:{tbl}[{'/'.join(ops)}]")
        for ex in (node.get("externals") or []):
            tags.append(ex)
        tag_str = f"  [{', '.join(tags)}]" if tags else ""
        lines.append(f"{prefix}{branch}{_md_code(node.get('symbol'))} ({loc}){tag_str}")
        children = [c for c in (node.get("children") or []) if not (hide_noise and c.get("folded"))]
        child_prefix = "" if is_root else prefix + ("    " if is_last else "│   ")
        for i, ch in enumerate(children):
            walk(ch, child_prefix, i == len(children) - 1, False)

    walk(tree, "", True, True)
    return lines


def load_narratives(out_dir: Path) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    nar_dir = out_dir / "narrative"
    overview: dict[str, Any] = {}
    features: dict[str, dict[str, Any]] = {}
    if not nar_dir.is_dir():
        return overview, features
    ov_path = nar_dir / "_overview.json"
    if ov_path.exists():
        try:
            overview = json.loads(ov_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            overview = {}
    for p in sorted(nar_dir.glob("*.json")):
        if p.name.startswith("_"):
            continue
        try:
            features[p.stem] = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
    return overview, features


def _sorted_dep_map(deps: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(deps, dict):
        return {}
    return dict(sorted(deps.items(), key=lambda kv: (-int(kv[1]) if isinstance(kv[1], (int, float)) else 0, str(kv[0]))))


def _sort_entries(entries: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    return sorted(
        list(entries or []),
        key=lambda e: (
            str(e.get("method") or ""),
            str(e.get("full_path") or e.get("path") or ""),
            str(e.get("file") or ""),
            int(e.get("line") or 0),
        ),
    )


def _normalize_coupling(
    raw: dict[str, Any] | None,
    *,
    depends_on: dict[str, Any],
    used_by: dict[str, Any],
    endpoint_count: int,
    job_count: int,
    graphql_count: int,
) -> dict[str, Any]:
    c = raw or {}
    fan_in = int(c.get("fan_in", len(used_by)))
    fan_out = int(c.get("fan_out", len(depends_on)))
    inst = float(c["instability"]) if "instability" in c else (round(fan_out / (fan_in + fan_out), 3) if (fan_in + fan_out) > 0 else 0.0)
    return {
        "fan_in": fan_in,
        "fan_out": fan_out,
        "instability": round(inst, 3),
        "max_call_depth": int(c.get("max_call_depth", 0)),
        "endpoint_count": int(c.get("endpoint_count", endpoint_count)),
        "job_count": int(c.get("job_count", job_count)),
        "graphql_count": int(c.get("graphql_count", graphql_count)),
    }


def _collect_unified_view(
    codemap_data: dict[str, Any],
    overview: dict[str, Any],
    narratives: dict[str, dict[str, Any]],
    stale_features: list[str] | None = None,
    *,
    prev_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Normalize both single-repo and fullstack codemap_data into one uniform view model (#61, #68, #70)."""
    from callgraph import compute_health_score

    is_fs = codemap_data.get("mode") == "fullstack"
    layer_descs: dict[str, str] = overview.get("layer_descriptions") or {}
    stale_set = set(stale_features or [])

    layers_list: list[dict[str, Any]] = []
    smells: list[dict[str, str]] = []
    features_list: list[dict[str, Any]] = []
    all_tables_map: dict[str, dict[str, Any]] = {}
    draft_features: set[str] = set()
    total_jobs = 0
    total_graphql = 0

    health_score = codemap_data.get("health_score") or compute_health_score(codemap_data)
    default_ide = str(codemap_data.get("default_ide") or "")
    unmatched_fe_calls = sorted(
        list(codemap_data.get("unmatched_fe_calls") or []),
        key=lambda x: (str(x.get("method") or ""), str(x.get("url") or ""), str(x.get("file") or ""), int(x.get("line") or 0)),
    )
    unmatched_be_apis = sorted(
        list(codemap_data.get("unmatched_be_apis") or []),
        key=lambda x: (str(x.get("feature") or ""), str(x.get("method") or ""), str(x.get("path") or ""), str(x.get("file") or "")),
    )

    if is_fs:
        fe = codemap_data["frontend"]
        be = codemap_data["backend"]
        title = overview.get("title") or f"{be['repo_name']} × {fe['repo_name']} 全栈图谱"
        git_label = (
            f"BE {(be.get('git') or {}).get('commit') or '-'} · "
            f"FE {(fe.get('git') or {}).get('commit') or '-'}"
        )
        primary_repo = be["repo"]
        fe_repo = fe["repo"]
        be_repo = be["repo"]

        for tag, rdata in (("前端", fe), ("后端", be)):
            for lname, lstat in sorted(rdata["layers"].items(), key=lambda kv: (-kv[1]["file_count"], kv[0])):
                dep_sorted = _sorted_dep_map(lstat.get("depends_on"))
                deps = "、".join(f"{k}({v})" for k, v in list(dep_sorted.items())[:3])
                layers_list.append(
                    {
                        "repo_tag": tag,
                        "name": lname,
                        "file_count": lstat.get("file_count", 0),
                        "symbol_count": lstat.get("symbol_count", 0),
                        "depends_on": dep_sorted,
                        "depends_on_str": deps,
                        "desc": layer_descs.get(lname) or layer_descs.get(f"{tag}/{lname}") or "",
                    }
                )
            smells.extend(rdata.get("smells", []))

        for fkey, u in codemap_data["unified_features"].items():
            nar = narratives.get(fkey) or {}
            is_draft = bool(nar.get("_draft") is True)
            if is_draft:
                draft_features.add(fkey)
            zh_name = nar.get("zh_name") or (u["name_hints"][0] if u.get("name_hints") else fkey)
            mgroup = nar.get("menu_group") or (u["menu_groups"][0] if u.get("menu_groups") else ("后端独立服务" if not u.get("fe_pages") else "业务功能模块"))
            be_apis = u.get("be_apis", [])
            be_jobs = _sort_entries(u.get("be_jobs"))
            be_graphql = _sort_entries(u.get("be_graphql"))
            total_jobs += len(be_jobs)
            total_graphql += len(be_graphql)
            entry_cnt = len(u.get("fe_pages", [])) + len(be_apis) + len(be_jobs) + len(be_graphql)
            fe_cnt = len(u.get("fe_files", []))
            be_cnt = len(u.get("be_files", []))
            depends_sorted = _sorted_dep_map(u.get("depends_on"))
            used_by_sorted = _sorted_dep_map(u.get("used_by"))
            coupling = _normalize_coupling(
                u.get("coupling"),
                depends_on=depends_sorted,
                used_by=used_by_sorted,
                endpoint_count=len(be_apis),
                job_count=len(be_jobs),
                graphql_count=len(be_graphql),
            )

            # Merge table catalog
            nar_tbl_desc = {t["name"]: t.get("desc", "") for t in (nar.get("tables") or []) if isinstance(t, dict) and t.get("name")}
            nar_tbl_ops = {t["name"]: t.get("ops", "R/W") for t in (nar.get("tables") or []) if isinstance(t, dict) and t.get("name")}
            merged_tbl_names = sorted(set(u.get("tables", {}).keys()) | set(nar_tbl_desc.keys()))
            for tname in merged_tbl_names:
                ops = nar_tbl_ops.get(tname) or "/".join(u.get("tables", {}).get(tname, ["R", "W"]))
                rec = all_tables_map.setdefault(tname, {"name": tname, "features": [], "ops": set(), "desc": ""})
                if fkey not in rec["features"]:
                    rec["features"].append(fkey)
                for ch in str(ops).replace("/", ""):
                    if ch in ("R", "W"):
                        rec["ops"].add(ch)
                if nar_tbl_desc.get(tname) and not rec["desc"]:
                    rec["desc"] = nar_tbl_desc[tname]

            features_list.append(
                {
                    "key": fkey,
                    "fe_key": u.get("fe_key"),
                    "be_key": u.get("be_key"),
                    "zh_name": zh_name,
                    "menu_group": mgroup,
                    "one_liner": nar.get("one_liner") or f"涉及前端 {fe_cnt} 个文件、后端 {be_cnt} 个文件，已打通 {len(u.get('fullstack_links', []))} 条前后端链路。",
                    "has_narrative": bool(nar),
                    "is_draft": is_draft,
                    "is_stale": fkey in stale_set,
                    "narrative": nar,
                    "file_count": fe_cnt + be_cnt,
                    "entry_count": entry_cnt,
                    "matched_count": len(u.get("fullstack_links", [])),
                    "table_count": len(merged_tbl_names),
                    "fe_pages": u.get("fe_pages", []),
                    "be_apis": be_apis,
                    "be_jobs": be_jobs,
                    "be_graphql": be_graphql,
                    "fullstack_links": u.get("fullstack_links", []),
                    "fe_files": u.get("fe_files", []),
                    "be_files": u.get("be_files", []),
                    "tables": dict(sorted((u.get("tables") or {}).items())),
                    "external_services": sorted(set(str(x) for x in (u.get("external_services") or []))),
                    "statuses": sorted(set(str(x) for x in (u.get("statuses") or []))),
                    "depends_on": depends_sorted,
                    "used_by": used_by_sorted,
                    "coupling": coupling,
                }
            )

        narrated_cnt = sum(1 for f in features_list if f["has_narrative"])
        nar_pct = round(narrated_cnt * 100 / len(features_list)) if features_list else 100
        metrics = {
            "features": len(features_list),
            "narrated_features": narrated_cnt,
            "narrative_pct": nar_pct,
            "draft_features": len(draft_features),
            "code_files": fe["totals"]["code_files"] + be["totals"]["code_files"],
            "matched_routes": codemap_data["matched_route_count"],
            "unmatched_fe_calls": int(codemap_data.get("unmatched_fe_calls_count", len(unmatched_fe_calls))),
            "unmatched_be_apis": int(codemap_data.get("unmatched_be_apis_count", len(unmatched_be_apis))),
            "jobs": total_jobs,
            "graphql": total_graphql,
            "tables": len(all_tables_map),
            "pruned_ghosts": fe["totals"]["pruned_ghost_edges"] + be["totals"]["pruned_ghost_edges"],
            "stale_features": len(stale_set),
            "health_score": int(health_score.get("score", 100)),
            "health_grade": str(health_score.get("grade", "A")),
        }
        matched_links = codemap_data.get("matched_links", [])
        repo_role = "fullstack"
    else:
        rdata = codemap_data
        title = overview.get("title") or f"{rdata['repo_name']} 代码图谱"
        git_label = f"{rdata['git'].get('commit') or '-'} ({rdata['git'].get('branch') or '-'})"
        primary_repo = rdata["repo"]
        fe_repo = rdata["repo"] if rdata["repo_role"] == "frontend" else ""
        be_repo = rdata["repo"] if rdata["repo_role"] != "frontend" else ""
        repo_role = rdata["repo_role"]
        matched_links = []

        for lname, lstat in sorted(rdata["layers"].items(), key=lambda kv: (-kv[1]["file_count"], kv[0])):
            dep_sorted = _sorted_dep_map(lstat.get("depends_on"))
            deps = "、".join(f"{k}({v})" for k, v in list(dep_sorted.items())[:3])
            layers_list.append(
                {
                    "repo_tag": "",
                    "name": lname,
                    "file_count": lstat["file_count"],
                    "symbol_count": lstat["symbol_count"],
                    "depends_on": dep_sorted,
                    "depends_on_str": deps,
                    "desc": layer_descs.get(lname) or "",
                }
            )
        smells.extend(rdata.get("smells", []))

        for fkey, fstat in rdata["features"].items():
            nar = narratives.get(fkey) or {}
            is_draft = bool(nar.get("_draft") is True)
            if is_draft:
                draft_features.add(fkey)
            zh_name = nar.get("zh_name") or (fstat["name_hints"][0] if fstat.get("name_hints") else fkey)
            mgroup = nar.get("menu_group") or (fstat["menu_groups"][0] if fstat.get("menu_groups") else "业务功能模块")
            fe_pages = [c for c in fstat.get("call_chains", []) if c.get("kind") == "page"]
            be_apis = [c for c in fstat.get("call_chains", []) if c.get("kind") == "api"]
            be_jobs = _sort_entries(fstat.get("be_jobs") or [c for c in fstat.get("call_chains", []) if c.get("kind") == "job"])
            be_graphql = _sort_entries(fstat.get("be_graphql") or [c for c in fstat.get("call_chains", []) if c.get("kind") == "graphql"])
            total_jobs += len(be_jobs)
            total_graphql += len(be_graphql)
            entry_cnt = len(fe_pages) + len(be_apis) + len(be_jobs) + len(be_graphql)
            depends_sorted = _sorted_dep_map(fstat.get("depends_on"))
            used_by_sorted = _sorted_dep_map(fstat.get("used_by"))
            coupling = _normalize_coupling(
                fstat.get("coupling"),
                depends_on=depends_sorted,
                used_by=used_by_sorted,
                endpoint_count=len(be_apis),
                job_count=len(be_jobs),
                graphql_count=len(be_graphql),
            )
            nar_tbl_desc = {t["name"]: t.get("desc", "") for t in (nar.get("tables") or []) if isinstance(t, dict) and t.get("name")}
            nar_tbl_ops = {t["name"]: t.get("ops", "R/W") for t in (nar.get("tables") or []) if isinstance(t, dict) and t.get("name")}
            merged_tbl_names = sorted(set(fstat.get("tables", {}).keys()) | set(nar_tbl_desc.keys()))
            for tname in merged_tbl_names:
                ops = nar_tbl_ops.get(tname) or "/".join(fstat.get("tables", {}).get(tname, ["R", "W"]))
                rec = all_tables_map.setdefault(tname, {"name": tname, "features": [], "ops": set(), "desc": ""})
                if fkey not in rec["features"]:
                    rec["features"].append(fkey)
                for ch in str(ops).replace("/", ""):
                    if ch in ("R", "W"):
                        rec["ops"].add(ch)
                if nar_tbl_desc.get(tname) and not rec["desc"]:
                    rec["desc"] = nar_tbl_desc[tname]

            features_list.append(
                {
                    "key": fkey,
                    "fe_key": fkey if repo_role == "frontend" else None,
                    "be_key": fkey if repo_role != "frontend" else None,
                    "zh_name": zh_name,
                    "menu_group": mgroup,
                    "one_liner": nar.get("one_liner") or f"共 {fstat['file_count']} 个代码文件，{entry_cnt} 个业务入口。",
                    "has_narrative": bool(nar),
                    "is_draft": is_draft,
                    "is_stale": fkey in stale_set,
                    "narrative": nar,
                    "file_count": fstat["file_count"],
                    "entry_count": entry_cnt,
                    "matched_count": 0,
                    "table_count": len(merged_tbl_names),
                    "fe_pages": fe_pages,
                    "be_apis": be_apis,
                    "be_jobs": be_jobs,
                    "be_graphql": be_graphql,
                    "fullstack_links": [],
                    "fe_files": fstat["files"] if repo_role == "frontend" else [],
                    "be_files": fstat["files"] if repo_role != "frontend" else [],
                    "tables": dict(sorted((fstat.get("tables") or {}).items())),
                    "external_services": sorted(set(str(x) for x in (fstat.get("external_services") or []))),
                    "statuses": sorted(set(str(x) for x in (fstat.get("statuses") or []))),
                    "depends_on": depends_sorted,
                    "used_by": used_by_sorted,
                    "coupling": coupling,
                }
            )

        narrated_cnt = sum(1 for f in features_list if f["has_narrative"])
        nar_pct = round(narrated_cnt * 100 / len(features_list)) if features_list else 100
        metrics = {
            "features": len(features_list),
            "narrated_features": narrated_cnt,
            "narrative_pct": nar_pct,
            "draft_features": len(draft_features),
            "code_files": rdata["totals"]["code_files"],
            "matched_routes": 0,
            "unmatched_fe_calls": 0,
            "unmatched_be_apis": 0,
            "jobs": total_jobs,
            "graphql": total_graphql,
            "tables": len(all_tables_map),
            "pruned_ghosts": rdata["totals"]["pruned_ghost_edges"],
            "stale_features": len(stale_set),
            "health_score": int(health_score.get("score", 100)),
            "health_grade": str(health_score.get("grade", "A")),
        }

    features_list.sort(
        key=lambda f: (
            -int(f.get("file_count") or 0),
            -int(f.get("entry_count") or 0),
            str(f.get("key") or ""),
        )
    )
    smells.sort(key=lambda s: (str(s.get("kind") or ""), str(s.get("title") or ""), str(s.get("detail") or "")))
    all_tables = [
        {"name": k, "features": sorted(v["features"]), "ops": "/".join(sorted(v["ops"])) or "R/W", "desc": v["desc"]}
        for k, v in sorted(all_tables_map.items())
    ]

    diff_summary: dict[str, Any] | None = None
    if isinstance(prev_data, dict):
        from export import compute_codemap_diff

        diff_summary = compute_codemap_diff(prev_data, codemap_data)

    return {
        "mode": "fullstack" if is_fs else "single",
        "repo_role": repo_role,
        "title": title,
        "generated_at": codemap_data.get("generated_at", ""),
        "git_label": git_label,
        "primary_repo": primary_repo,
        "fe_repo": fe_repo,
        "be_repo": be_repo,
        "default_ide": default_ide,
        "health_score": health_score,
        "diff_summary": diff_summary,
        "overview": overview,
        "metrics": metrics,
        "stale_features": sorted(stale_set),
        "draft_features": sorted(draft_features),
        "layers": layers_list,
        "features": features_list,
        "matched_links": matched_links,
        "unmatched_fe_calls": unmatched_fe_calls,
        "unmatched_be_apis": unmatched_be_apis,
        "all_tables": all_tables,
        "smells": smells,
    }


def render_feature_deps_mermaid(view: dict[str, Any], *, max_edges: int = 24) -> str:
    """Build a deterministic `graph LR` Mermaid diagram for cross-feature dependencies."""
    feats = view.get("features") or []
    valid_keys = {f["key"]: f.get("zh_name") or f["key"] for f in feats}
    edges: list[tuple[str, str, int]] = []
    for f in feats:
        src = f["key"]
        for dst, cnt in (f.get("depends_on") or {}).items():
            if dst in valid_keys and dst != src:
                weight = int(cnt) if isinstance(cnt, (int, float)) else 1
                edges.append((src, dst, weight))
    if not edges:
        return ""
    edges.sort(key=lambda x: (-x[2], x[0], x[1]))
    lines = ["graph LR"]
    for src, dst, cnt in edges[:max_edges]:
        src_lbl = _mermaid_label(f"{valid_keys[src]} ({src})")
        dst_lbl = _mermaid_label(f"{valid_keys[dst]} ({dst})")
        lines.append(f'  {mermaid_id(src)}["{src_lbl}"] -->|{cnt}| {mermaid_id(dst)}["{dst_lbl}"]')
    return "\n".join(lines)


def render_layer_deps_mermaid(view: dict[str, Any], *, max_edges: int = 18) -> str:
    """Build a deterministic `graph LR` Mermaid diagram for architecture layer dependencies (#66)."""
    layer_edges: list[tuple[str, str, int]] = []
    for lyr in view.get("layers") or []:
        prefix = f"{lyr['repo_tag']}_" if lyr.get("repo_tag") else ""
        src = f"{prefix}{lyr['name']}"
        for dst_name, cnt in (lyr.get("depends_on") or {}).items():
            dst = f"{prefix}{dst_name}"
            if dst != src:
                weight = int(cnt) if isinstance(cnt, (int, float)) else 1
                layer_edges.append((src, dst, weight))
    if not layer_edges:
        return ""
    layer_edges.sort(key=lambda x: (-x[2], x[0], x[1]))
    lines = ["graph LR"]
    for a, b, c in layer_edges[:max_edges]:
        lines.append(f'  {mermaid_id(a)}["{_mermaid_label(a)}"] -->|{c}| {mermaid_id(b)}["{_mermaid_label(b)}"]')
    return "\n".join(lines)


def render_tables_mermaid(view: dict[str, Any], *, max_edges: int = 28) -> str:
    """Build a deterministic `graph LR` Mermaid diagram linking modules to shared/key DB tables (#67)."""
    tables = view.get("all_tables") or []
    if not tables:
        return ""
    shared = [t for t in tables if len(t.get("features") or []) >= 2]
    chosen = shared if shared else (tables if len(tables) <= 12 else [])
    if not chosen:
        return ""
    feat_labels = {f["key"]: f.get("zh_name") or f["key"] for f in (view.get("features") or [])}
    lines = ["graph LR"]
    emitted = 0
    for tbl in sorted(chosen, key=lambda t: (-len(t.get("features") or []), str(t.get("name") or ""))):
        tname = str(tbl.get("name") or "")
        tid = mermaid_id(f"tbl_{tname}")
        ops = _mermaid_label(tbl.get("ops") or "R/W")
        for fk in sorted(tbl.get("features") or []):
            if emitted >= max_edges:
                break
            flbl = _mermaid_label(f"{feat_labels.get(fk, fk)} ({fk})")
            lines.append(f'  {mermaid_id(fk)}["{flbl}"] -->|"{ops}"| {tid}[("{_mermaid_label(tname)}")]')
            emitted += 1
        if emitted >= max_edges:
            break
    return "\n".join(lines) if emitted > 0 else ""


def write_skeleton_md(view: dict[str, Any], stale_features: list[str], out_path: Path) -> None:
    """Write MODULES.skeleton.md containing factual call trees, jobs/GraphQL & unmatched audit (#64, #65)."""
    m = view["metrics"]
    hs = view.get("health_score") or {"score": m.get("health_score", 100), "grade": m.get("health_grade", "A")}
    lines = [
        f"# {view['title']} — 静态事实骨架",
        "",
        f"> 生成：{view['generated_at']} · {view['git_label']} · 架构健康分：{hs['score']}/100（{hs['grade']} 级）",
        f"> 统计：业务功能 {m['features']} · 源码文件 {m['code_files']} · 全栈打通链路 {m['matched_routes']} · 异步任务 {m.get('jobs', 0)} · GraphQL {m.get('graphql', 0)} · 数据库表 {m['tables']} · 已剪幽灵边 {m['pruned_ghosts']}",
        "",
        "## 待补齐 / 已过期模块清单",
        "",
    ]
    missing = [f["key"] for f in view["features"] if not f["has_narrative"]]
    drafts = [f["key"] for f in view["features"] if f.get("is_draft")]
    lines.append(f"- **缺少通俗精讲（`narrative/<key>.json`）：** {', '.join(_md_code(k) for k in missing) or '全部已补齐 ✅'}")
    lines.append(f"- **待润色草稿（`_draft: true`）：** {', '.join(_md_code(k) for k in drafts) or '无'}")
    lines.append(f"- **代码变更待刷新：** {', '.join(_md_code(k) for k in stale_features) or '无'}")
    lines += ["", "## 一、架构分层", "", "| 端 | 层 | 文件 | 符号 | 主要依赖 |", "|---|---|---:|---:|---|"]
    for lyr in view["layers"]:
        lines.append(
            f"| {_md_cell(lyr['repo_tag'] or '-')} | {_md_code(_md_cell(lyr['name']))} | {lyr['file_count']} | "
            f"{lyr['symbol_count']} | {_md_cell(lyr['depends_on_str'] or '-')} |"
        )

    lines += ["", "## 二、业务功能与预提取调用链", ""]
    if not view["features"]:
        lines.append("> 暂未识别出业务功能模块，请检查源码目录或排除规则。")
        lines.append("")
    for f in view["features"]:
        if f.get("is_draft"):
            status_tag = "📝草稿"
        elif f["has_narrative"]:
            status_tag = "✅ 已精讲"
        else:
            status_tag = "⏳ 待写 narrative"
        if f.get("is_stale"):
            status_tag += " · ⚠️ 代码变更待刷新"
        lines += [
            f"### {f['zh_name']} ({_md_code(f['key'])}) — {status_tag}",
            f"- **分组线索：** {f['menu_group']} · **文件数：** {f['file_count']} · **入口数：** {f['entry_count']} · **全栈匹配：** {f['matched_count']}",
        ]
        if f["tables"]:
            lines.append("- **识别库表：** " + "、".join(f"{_md_code(t)}({'/'.join(ops)})" for t, ops in f["tables"].items()))
        if f["external_services"]:
            lines.append("- **外部能力：** " + "、".join(f["external_services"]))
        if f["statuses"]:
            lines.append("- **状态常量：** " + "、".join(_md_code(s) for s in f["statuses"][:12]))
        if f["fe_pages"]:
            lines.append("- **前端页面：** " + "；".join(f"{_md_code(p['path'])}「{p['title']}」→ {_md_code(p['file'])}" for p in f["fe_pages"][:6]))
        if f["fullstack_links"]:
            lines.append("- **代表全栈链路：**")
            for lk in f["fullstack_links"][:5]:
                lines.append(
                    f"  - {_md_code(lk['method'] + ' ' + lk['be_path'])}："
                    f"{_md_code(str(lk['fe_file']) + ':' + str(lk['fe_line']))} → "
                    f"{_md_code(str(lk['be_file']) + ':' + str(lk['be_line']))} ({_md_code(lk['be_handler'])})"
                )
                for tl in format_tree_lines(lk.get("be_tree"), max_lines=8):
                    lines.append(f"    {tl}")
        elif f["be_apis"]:
            lines.append("- **代表后端入口调用树：**")
            for ep in f["be_apis"][:4]:
                lines.append(f"  - {_md_code(ep['method'] + ' ' + ep['full_path'])} ({_md_code(str(ep['file']) + ':' + str(ep['line']))})")
                for tl in format_tree_lines(ep.get("tree"), max_lines=8):
                    lines.append(f"    {tl}")
        if f.get("be_jobs"):
            lines.append("- **后台异步/定时任务：**")
            for job in f["be_jobs"][:4]:
                jpath = job.get("full_path") or job.get("path") or job.get("handler") or ""
                lines.append(f"  - {_md_code(str(job.get('method', 'JOB')) + ' ' + str(jpath))} ({_md_code(str(job.get('file', '')) + ':' + str(job.get('line', 0)))})")
                for tl in format_tree_lines(job.get("tree"), max_lines=6):
                    lines.append(f"    {tl}")
        if f.get("be_graphql"):
            lines.append("- **GraphQL 查询/变更：**")
            for gql in f["be_graphql"][:4]:
                gpath = gql.get("full_path") or gql.get("path") or gql.get("handler") or ""
                lines.append(f"  - {_md_code(str(gql.get('method', 'GQL')) + ' ' + str(gpath))} ({_md_code(str(gql.get('file', '')) + ':' + str(gql.get('line', 0)))})")
                for tl in format_tree_lines(gql.get("tree"), max_lines=6):
                    lines.append(f"    {tl}")
        lines.append("")

    unm_fe = view.get("unmatched_fe_calls") or []
    unm_be = view.get("unmatched_be_apis") or []
    if unm_fe or unm_be:
        lines += ["## 三、未匹配前后端路由审计", ""]
        if unm_fe:
            lines += ["### 未匹配前端调用", "", "| 方法 | 前端请求 URL | 来源位置 |", "|---|---|---|"]
            for x in unm_fe[:30]:
                lines.append(
                    f"| {_md_code(_md_cell(x.get('method', '')))} | {_md_code(_md_cell(x.get('url', '')))} | "
                    f"{_md_code(_md_cell(str(x.get('file', '')) + ':' + str(x.get('line', 0))))} |"
                )
            lines.append("")
        if unm_be:
            lines += ["### 未匹配后端接口", "", "| 模块 | 方法 | 后端路径 | 来源位置 |", "|---|---|---|---|"]
            for x in unm_be[:30]:
                lines.append(
                    f"| {_md_code(_md_cell(x.get('feature', '')))} | {_md_code(_md_cell(x.get('method', '')))} | "
                    f"{_md_code(_md_cell(x.get('path', '')))} | "
                    f"{_md_code(_md_cell(str(x.get('file', '')) + ':' + str(x.get('line', 0))))} |"
                )
            lines.append("")

    out_path.write_text("\n".join(lines).rstrip("\n") + "\n", encoding="utf-8")


ACTOR_LABELS = {"user": "用户", "system": "系统", "ai": "AI", "external": "外部服务"}
TLDR_KEYS = ["干什么的", "怎么用", "记住这一点"]


def _code_refs_md(code: Any) -> str:
    refs = code if isinstance(code, list) else ([code] if code else [])
    parts = []
    for c in refs:
        if not isinstance(c, dict) or not c.get("file"):
            continue
        loc = f"{c['file']}:{c['line']}" if c.get("line") else c["file"]
        sym = f"{c['symbol']} · " if c.get("symbol") else ""
        note = f"（{c['note']}）" if c.get("note") else ""
        parts.append(f"{_md_code(sym + loc)}{note}")
    return "；".join(parts)


def _flow_md(nodes: list[dict[str, Any]], counter: list[int], indent: str = "") -> list[str]:
    """Business flow (narrative v2 `flow`) as nested bullets: steps numbered, decisions with yes/no, loops grouped."""
    out: list[str] = []
    for n in nodes:
        kind = n.get("kind") or "step"
        if kind == "loop":
            desc = f"：{n['desc']}" if n.get("desc") else ""
            out.append(f"{indent}- 【重复】**{n.get('title') or '重复以下步骤'}**{desc}")
            out += _flow_md(n.get("steps") or [], counter, indent + "  ")
            continue
        if kind == "decision":
            desc = f" {n['desc']}" if n.get("desc") else ""
            out.append(f"{indent}- 【判断】**{n.get('question') or n.get('title') or ''}**{desc}")
            if n.get("yes"):
                out.append(f"{indent}  - {n.get('yes_label') or '是'} → {n['yes']}")
            if n.get("no"):
                out.append(f"{indent}  - {n.get('no_label') or '否'} → {n['no']}")
        else:
            counter[0] += 1
            actor = n.get("actor_label") or ACTOR_LABELS.get(n.get("actor") or "", "系统")
            out.append(f"{indent}- **{counter[0]:02d} {n.get('title', '')}**（{actor}）：{n.get('desc', '')}")
        if n.get("why"):
            out.append(f"{indent}  - 为什么：{n['why']}")
        refs = _code_refs_md(n.get("code"))
        if refs:
            out.append(f"{indent}  - 代码：{refs}")
    return out


def _flow_titles(nodes: list[dict[str, Any]]) -> list[str]:
    titles: list[str] = []
    for n in nodes:
        kind = n.get("kind") or "step"
        if kind == "loop":
            inner = " → ".join(_flow_titles(n.get("steps") or []))
            titles.append(f"（{n.get('title') or '重复'}：{inner}）")
        elif kind == "step" and n.get("title"):
            titles.append(n["title"])
    return titles


def _rule_md(item: Any) -> str:
    if isinstance(item, str):
        return f"- {item}"
    title = f"**{item.get('title')}**：" if item.get("title") else ""
    refs = _code_refs_md(item.get("code"))
    return f"- {title}{item.get('desc', '')}" + (f"（代码：{refs}）" if refs else "")


def write_feature_flow_md(
    feat: dict[str, Any],
    out_path: Path,
    *,
    prev_feat: dict[str, Any] | None = None,
    next_feat: dict[str, Any] | None = None,
    feature_names: dict[str, str] | None = None,
) -> None:
    """Write beginner-friendly deep-dive Markdown flows/<key>.md."""
    nar = feat.get("narrative") or {}
    badges: list[str] = []
    if feat.get("is_stale"):
        badges.append("⚠️ 代码变更待刷新")
    if feat.get("is_draft"):
        badges.append("📝草稿")
    badge_str = f" · {' · '.join(badges)}" if badges else ""
    lines = [
        "[← 返回全局模块地图](../MODULES.md)",
        "",
        f"# {feat['zh_name']}（{_md_code(feat['key'])}）业务逻辑与调用链详解",
        "",
        f"> 所属板块：{feat['menu_group']} · 使用角色：{nar.get('roles') or '业务人员/管理员'} · 入口数：{feat['entry_count']} · 涉及文件：{feat['file_count']}{badge_str}",
        "",
        f"**一句话定位：** {feat['one_liner']}",
        "",
    ]
    flow = nar.get("flow") or []
    tldr = nar.get("tldr") or []
    if tldr:
        lines += ["## 30 秒看懂", ""]
        for i, t in enumerate(tldr):
            k, v = ((t.get("k") or TLDR_KEYS[i % 3]), t.get("v", "")) if isinstance(t, dict) else (TLDR_KEYS[i % 3], t)
            lines.append(f"- **{k}：** {_strip_tldr_prefix(k, v)}")
        lines.append("")
    if nar.get("example"):
        lines += ["## 举个例子", "", nar["example"], ""]
    if flow:
        lines += ["## 业务流程：一步一步怎么走", ""]
        lines += _flow_md(flow, [0])
        lines.append("")
    elif nar.get("story"):
        lines += ["## 大白话业务故事", "", nar["story"], ""]

    rules_v2 = nar.get("rules") or []
    rules = rules_v2 or nar.get("business_rules") or []
    pitfalls = nar.get("pitfalls") or []
    if rules:
        lines += ["## 关键规则", ""] + [_rule_md(r) for r in rules] + [""]
    if pitfalls:
        lines += ["## 容易踩的坑", ""] + [_rule_md(p) for p in pitfalls] + [""]

    glossary = [g for g in (nar.get("glossary") or []) if isinstance(g, dict) and g.get("term")]
    if glossary:
        lines += ["## 术语小抄", "", "| 词 | 意思 |", "|---|---|"]
        lines += [f"| {_md_cell(g['term'])} | {_md_cell(g.get('plain', ''))} |" for g in glossary]
        lines.append("")

    steps = nar.get("key_steps") or []
    if steps:
        heading = "## 技术视角：一次请求经过哪些代码" if flow else "## 端到端主干流程（大白话 ↔ 代码行号对照）"
        lines += [heading, ""]
        if nar.get("sequence_mermaid"):
            lines += ["```mermaid", nar["sequence_mermaid"].strip(), "```", ""]
        lines += ["| 步骤 | 所在层 | 业务动作（大白话） | 做了什么处理与判断 | 源码位置 |", "|---:|---|---|---|---|"]
        for i, st in enumerate(steps, 1):
            loc_raw = f"{st.get('file', '')}:{st.get('line', '')}" if st.get("line") else str(st.get("file", ""))
            loc = _md_code(_md_cell(loc_raw))
            sym = f"{_md_code(_md_cell(st['symbol']))} " if st.get("symbol") else ""
            lines.append(
                f"| {i} | {_md_code(_md_cell(st.get('layer', '')))} | **{_md_cell(st.get('title', ''))}** | "
                f"{_md_cell(st.get('plain_desc', ''))} | {sym}{loc} |"
            )
        lines.append("")
    if flow and nar.get("story"):
        lines += ["## 完整业务故事", "", nar["story"], ""]

    sm = nar.get("state_machine") or {}
    if sm.get("states") or sm.get("mermaid") or feat.get("statuses"):
        lines += ["## 状态流转", ""]
        if sm.get("mermaid"):
            lines += ["```mermaid", sm["mermaid"].strip(), "```", ""]
        if sm.get("states"):
            lines += ["| 状态值 | 含义说明 |", "|---|---|"]
            for s in sm["states"]:
                if isinstance(s, dict):
                    lines.append(f"| {_md_code(_md_cell(s.get('code', '')))} | {_md_cell(s.get('desc', ''))} |")
                else:
                    lines.append(f"| {_md_code(_md_cell(s))} | - |")
            lines.append("")
        elif feat.get("statuses"):
            lines.append("检测到的状态值：" + "、".join(_md_code(s) for s in feat["statuses"]))
            lines.append("")

    nar_tables = nar.get("tables") or []
    if nar_tables or feat.get("tables"):
        lines += ["## 数据库表读写与外部依赖", ""]
        lines += ["| 数据库表 | 读/写 | 业务用途说明 |", "|---|---|---|"]
        if nar_tables:
            for t in nar_tables:
                if isinstance(t, dict):
                    lines.append(
                        f"| {_md_code(_md_cell(t.get('name', '')))} | {_md_code(_md_cell(t.get('ops', 'R/W')))} | "
                        f"{_md_cell(t.get('desc', ''))} |"
                    )
                else:
                    lines.append(f"| {_md_code(_md_cell(t))} | `R/W` | - |")
        else:
            for t, ops in feat.get("tables", {}).items():
                lines.append(f"| {_md_code(_md_cell(t))} | {_md_code('/'.join(ops))} | 静态 SQL/ORM 识别 |")
        lines.append("")
        exts = nar.get("external_deps") or feat.get("external_services") or []
        if exts:
            lines.append("**外部服务/能力：** " + "、".join(str(x) for x in exts))
            lines.append("")

    depends_on = feat.get("depends_on") or {}
    used_by = feat.get("used_by") or {}
    if depends_on or used_by:
        fnames = feature_names or {}

        def _fmt_dep_links(dmap: dict[str, Any]) -> str:
            parts: list[str] = []
            for dk, cnt in dmap.items():
                label = f"{fnames[dk]} ({dk})" if dk in fnames and fnames[dk] != dk else dk
                link = f"[{label}]({dk}.md)" if (not fnames or dk in fnames) else _md_code(dk)
                parts.append(f"{link} ×{cnt}")
            return "、".join(parts)

        lines += ["## 跨模块依赖关系", ""]
        if depends_on:
            lines.append(f"- **依赖的下游模块：** {_fmt_dep_links(depends_on)}")
        if used_by:
            lines.append(f"- **被以下模块调用：** {_fmt_dep_links(used_by)}")
        lines.append("")

    has_entries = bool(
        feat.get("fe_pages")
        or feat.get("fullstack_links")
        or feat.get("be_apis")
        or feat.get("be_jobs")
        or feat.get("be_graphql")
    )
    if has_entries:
        lines += ["## 入口清单与静态调用树", ""]
        if feat.get("fe_pages"):
            lines.append("### 前端页面入口")
            for pg in feat["fe_pages"]:
                lines.append(f"- {_md_code(pg['path'])} 「{pg['title']}」 → {_md_code(pg['file'])}")
            lines.append("")
        if feat.get("fullstack_links"):
            all_fs = feat["fullstack_links"]
            lines.append("### 前后端已打通调用链")
            for lk in all_fs[:15]:
                lines.append(
                    f"- **{_md_code(lk['method'] + ' ' + lk['be_path'])}**：前端 {_md_code(str(lk['fe_file']) + ':' + str(lk['fe_line']))} → "
                    f"后端 {_md_code(str(lk['be_file']) + ':' + str(lk['be_line']))} ({_md_code(lk['be_handler'])})"
                )
                for tl in format_tree_lines(lk.get("be_tree"), max_lines=12):
                    lines.append(f"  {tl}")
            if len(all_fs) > 15:
                lines.append(f"\n> 注：共 {len(all_fs)} 条，此处展示前 15 条。")
            lines.append("")
        elif feat.get("be_apis"):
            all_apis = feat["be_apis"]
            lines.append("### 后端接口调用树")
            for ep in all_apis[:15]:
                lines.append(f"- **{_md_code(ep['method'] + ' ' + ep['full_path'])}** ({_md_code(str(ep['file']) + ':' + str(ep['line']))})")
                for tl in format_tree_lines(ep.get("tree"), max_lines=12):
                    lines.append(f"  {tl}")
            if len(all_apis) > 15:
                lines.append(f"\n> 注：共 {len(all_apis)} 条，此处展示前 15 条。")
            lines.append("")
        if feat.get("be_jobs"):
            all_jobs = feat["be_jobs"]
            lines.append("### 后台异步/定时任务")
            for job in all_jobs[:15]:
                jpath = job.get("full_path") or job.get("path") or job.get("handler") or ""
                lines.append(
                    f"- **{_md_code(str(job.get('method', 'JOB')) + ' ' + str(jpath))}** "
                    f"({_md_code(str(job.get('file', '')) + ':' + str(job.get('line', 0)))})"
                )
                for tl in format_tree_lines(job.get("tree"), max_lines=10):
                    lines.append(f"  {tl}")
            lines.append("")
        if feat.get("be_graphql"):
            all_gql = feat["be_graphql"]
            lines.append("### GraphQL 查询/变更入口")
            for gql in all_gql[:15]:
                gpath = gql.get("full_path") or gql.get("path") or gql.get("handler") or ""
                lines.append(
                    f"- **{_md_code(str(gql.get('method', 'GQL')) + ' ' + str(gpath))}** "
                    f"({_md_code(str(gql.get('file', '')) + ':' + str(gql.get('line', 0)))})"
                )
                for tl in format_tree_lines(gql.get("tree"), max_lines=10):
                    lines.append(f"  {tl}")
            lines.append("")

    nav_parts: list[str] = []
    if prev_feat:
        nav_parts.append(f"[← 上一个：{prev_feat['zh_name']}]({prev_feat['key']}.md)")
    nav_parts.append("[返回全局模块地图](../MODULES.md)")
    if next_feat:
        nav_parts.append(f"[下一个：{next_feat['zh_name']} →]({next_feat['key']}.md)")
    lines += ["---", "", " · ".join(nav_parts), ""]

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines).rstrip("\n") + "\n", encoding="utf-8")


def write_modules_md(view: dict[str, Any], out_dir: Path) -> None:
    """Compile beginner-friendly master MODULES.md (#62, #63, #64, #66, #67)."""
    ov = view.get("overview") or {}
    m = view["metrics"]
    hs = view.get("health_score") or {"score": m.get("health_score", 100), "grade": m.get("health_grade", "A")}
    stale_list = view.get("stale_features") or []
    draft_list = view.get("draft_features") or []
    findings = ov.get("findings") or view.get("smells") or []
    extra_entries = ""
    if m.get("jobs", 0):
        extra_entries += f" · 异步任务 **{m['jobs']}** 个"
    if m.get("graphql", 0):
        extra_entries += f" · GraphQL **{m['graphql']}** 个"
    lines = [
        f"# {view['title']} — 全局模块地图与调用链导读",
        "",
        f"> 生成时间：{view['generated_at']} · {view['git_label']} · 架构健康分：**{hs['score']}/100（{hs['grade']} 级）** · 交互看板：`codemap.html`（浏览器直接打开）",
        f"> 规模：业务功能 **{m['features']}** 个（精讲完成 **{m.get('narrated_features', 0)}/{m['features']} · {m.get('narrative_pct', 0)}%**） · 源码文件 **{m['code_files']}** 个 · 全栈打通链路 **{m['matched_routes']}** 条{extra_entries} · 识别库表 **{m['tables']}** 张 · 已过滤误连幽灵边 **{m['pruned_ghosts']}** 条",
    ]
    if stale_list:
        lines.append(
            f"> ⚠️ 代码变更待刷新（**{len(stale_list)}** 个模块）："
            + "、".join(_md_code(k) for k in stale_list)
        )
    if draft_list:
        lines.append(
            f"> 📝 待润色草稿（**{len(draft_list)}** 个模块）："
            + "、".join(_md_code(k) for k in draft_list)
        )

    toc_items = [
        "[架构分层](#二系统架构分层)",
        "[业务功能全景目录](#三业务功能全景目录)",
        "[各模块业务速览](#四各模块业务速览)",
    ]
    if view["all_tables"]:
        toc_items.append("[数据库表总览](#五数据库表总览)")
    if findings:
        toc_items.append("[架构体检](#六架构体检与值得注意的发现)")
    lines += [
        "",
        "**快速导航：** " + " · ".join(toc_items),
        "",
        "## 一、3 分钟看懂这个项目",
        "",
        ov.get("summary") or "本项目模块地图已由静态语法树引擎构建完成。点击下方具体模块详情文档或直接用浏览器打开同目录 `codemap.html` 即可查看可视化调用链路。",
        "",
    ]
    if ov.get("tech_stack"):
        lines.append("**核心技术栈：** " + " · ".join(_md_code(t) for t in ov["tech_stack"]))
        lines.append("")

    lines += ["## 二、系统架构分层", "", "| 端 | 架构层 | 文件数 | 符号数 | 主要依赖 | 分层职责（通俗说明） |", "|---|---|---:|---:|---|---|"]
    for lyr in view["layers"]:
        lines.append(
            f"| {_md_cell(lyr['repo_tag'] or '-')} | {_md_code(_md_cell(lyr['name']))} | {lyr['file_count']} | "
            f"{lyr['symbol_count']} | {_md_cell(lyr['depends_on_str'] or '-')} | {_md_cell(lyr['desc'] or '支撑层')} |"
        )

    layer_deps_mmd = render_layer_deps_mermaid(view)
    if layer_deps_mmd:
        lines += ["", "```mermaid", layer_deps_mmd, "```"]

    lines += ["", "## 三、业务功能全景目录", ""]
    if not view["features"]:
        lines.append("> 暂未识别出业务功能模块，请先运行 `codemap.py analyze` 或检查目录过滤配置。")
    else:
        lines += ["| 所属板块 | 业务功能 | 功能键 | 一句话说清做什么 | 入口数 | 涉及库表 | 详细调用链 |", "|---|---|---|---|---:|---:|---|"]
        for f in view["features"]:
            badges = ""
            if f.get("is_stale"):
                badges += " ⏳待刷新"
            if f.get("is_draft"):
                badges += " 📝草稿"
            lines.append(
                f"| {_md_cell(f['menu_group'])} | **{_md_cell(f['zh_name'])}**{badges} | {_md_code(_md_cell(f['key']))} | "
                f"{_md_cell(f['one_liner'])} | {f['entry_count']} | {f['table_count']} | [flows/{f['key']}.md](flows/{f['key']}.md) |"
            )

        # Architectural Coupling & Complexity table (#63)
        lines += [
            "",
            "### 模块耦合度与调用深度",
            "",
            "| 业务模块 | Fan-in（被依赖） | Fan-out（依赖下游） | 不稳定度 (I) | 最大调用深度 | 入口数 |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        for f in view["features"]:
            c = f.get("coupling") or {}
            lines.append(
                f"| **{_md_cell(f['zh_name'])}** ({_md_code(_md_cell(f['key']))}) | "
                f"{int(c.get('fan_in', 0))} | {int(c.get('fan_out', 0))} | "
                f"{float(c.get('instability', 0.0)):.2f} | {int(c.get('max_call_depth', 0))} | {f['entry_count']} |"
            )

    feat_deps_mmd = render_feature_deps_mermaid(view)
    if feat_deps_mmd:
        lines += ["", "### 业务模块依赖图", "", "```mermaid", feat_deps_mmd, "```"]

    # Async Jobs & GraphQL overview summary (#64)
    all_jobs_rows = [(f["key"], f["zh_name"], j) for f in view["features"] for j in (f.get("be_jobs") or [])]
    all_gql_rows = [(f["key"], f["zh_name"], g) for f in view["features"] for g in (f.get("be_graphql") or [])]
    if all_jobs_rows or all_gql_rows:
        lines += ["", "### 后台任务与 GraphQL 入口总览", ""]
        if all_jobs_rows:
            lines += ["| 模块 | 类型 | 任务/队列标识 | 源码位置 |", "|---|---|---|---|"]
            for fk, zname, job in all_jobs_rows[:25]:
                jpath = job.get("full_path") or job.get("path") or job.get("handler") or ""
                lines.append(
                    f"| {_md_cell(zname)} ({_md_code(fk)}) | {_md_code(_md_cell(job.get('method', 'JOB')))} | "
                    f"{_md_code(_md_cell(jpath))} | {_md_code(_md_cell(str(job.get('file', '')) + ':' + str(job.get('line', 0))))} |"
                )
            lines.append("")
        if all_gql_rows:
            lines += ["| 模块 | 操作类型 | GraphQL 名称 | 源码位置 |", "|---|---|---|---|"]
            for fk, zname, gql in all_gql_rows[:25]:
                gpath = gql.get("full_path") or gql.get("path") or gql.get("handler") or ""
                lines.append(
                    f"| {_md_cell(zname)} ({_md_code(fk)}) | {_md_code(_md_cell(gql.get('method', 'GQL')))} | "
                    f"{_md_code(_md_cell(gpath))} | {_md_code(_md_cell(str(gql.get('file', '')) + ':' + str(gql.get('line', 0))))} |"
                )
            lines.append("")

    lines += ["", "## 四、各模块业务速览", ""]
    if not view["features"]:
        lines.append("> 暂无模块速览。")
        lines.append("")
    for f in view["features"]:
        nar = f.get("narrative") or {}
        draft_suffix = " 📝草稿" if f.get("is_draft") else ""
        lines += [
            f"### {f['zh_name']}（{_md_code(f['key'])}）{draft_suffix}",
            "",
            f"- **做什么：** {f['one_liner']}",
        ]
        if nar.get("flow"):
            lines.append(f"- **业务主线：** {' → '.join(_flow_titles(nar['flow']))}")
        elif nar.get("story"):
            lines.append(f"- **业务主线：** {nar['story'].splitlines()[0]}")
        steps = nar.get("key_steps") or []
        if steps:
            chain_str = " → ".join(f"**{s.get('title', '')}** ({_md_code(s.get('symbol') or Path(s.get('file','')).name)})" for s in steps[:6])
            lines.append(f"- **主干调用链：** {chain_str}")
        if f["tables"]:
            lines.append("- **核心库表：** " + "、".join(_md_code(t) for t in list(f["tables"].keys())[:8]))
        lines.append(f"- **深度文档：** [查看完整规则、状态机与逐步代码走读 → flows/{f['key']}.md](flows/{f['key']}.md)")
        lines.append("")

    if view["all_tables"]:
        lines += ["## 五、数据库表总览", "", "| 表名 | 关联模块 | 读/写 | 用途说明 |", "|---|---|---|---|"]
        for t in view["all_tables"][:60]:
            fmods = "、".join(_md_code(_md_cell(x)) for x in t["features"])
            lines.append(f"| {_md_code(_md_cell(t['name']))} | {fmods} | {_md_code(_md_cell(t['ops']))} | {_md_cell(t['desc'] or '-')} |")
        if len(view["all_tables"]) > 60:
            lines.append(f"\n> 注：共 {len(view['all_tables'])} 条，此处展示前 60 条。")
        tables_mmd = render_tables_mermaid(view)
        if tables_mmd:
            lines += ["", "### 模块与共享库表关系图", "", "```mermaid", tables_mmd, "```"]
        lines.append("")

    if findings:
        lines += ["## 六、架构体检与值得注意的发现", ""]
        for it in findings:
            if isinstance(it, str):
                lines.append(f"- {it}")
            else:
                lines.append(f"- **{it.get('title', '')}**：{it.get('detail', '')}")
        lines.append("")

    lines += [
        "## 七、日常追问与增量刷新",
        "",
        "- **浏览器查看交互图谱**：直接打开本目录下的 `codemap.html`（支持搜索中文/接口/表名，点击代码行直接跳回 Cursor / VS Code / IDEA）。",
        "- **单点追问调用链**：在对话中说「用 codemap 追踪 `<接口或模块>` 的业务逻辑和调用链」。",
        "- **改动影响面反查**：在对话中说「改 `<函数或文件>` 会影响哪些接口和页面」。",
        "- **代码更新后增量刷新**：在对话中说「更新一下 codemap 图谱」（只增量刷新变动过的模块）。",
        "",
    ]

    (out_dir / "MODULES.md").write_text("\n".join(lines).rstrip("\n") + "\n", encoding="utf-8")


_VIEWER_SLOT = re.compile(r"__PAGE_TITLE__|__CODEMAP_JSON__")


def embed_viewer_json(value: Any) -> str:
    """JSON text that is safe to drop into a <script> element.

    `<` is written as a JS escape so a title or repo name cannot close the
    script tag or the surrounding HTML. The replacement is still valid JSON.
    """
    raw = json.dumps(value, ensure_ascii=False)
    return (
        raw.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def write_viewer_html(view: dict[str, Any], out_path: Path) -> None:
    """Compile zero-dependency interactive codemap.html dashboard."""
    tpl = TEMPLATE_PATH.read_text(encoding="utf-8")
    title = html.escape(f"{view.get('title') or ''} · CodeMap", quote=True)
    json_str = embed_viewer_json(view)

    def fill(match: re.Match[str]) -> str:
        # Insert each slot once. Do not scan the inserted title or JSON, or a
        # title of "__CODEMAP_JSON__" would swallow the payload.
        return title if match.group(0) == "__PAGE_TITLE__" else json_str

    rendered = _VIEWER_SLOT.sub(fill, tpl)
    if not rendered.endswith("\n"):
        rendered += "\n"
    out_path.write_text(rendered, encoding="utf-8")


def render_all(
    codemap_data: dict[str, Any],
    out_dir: Path,
    stale_features: list[str] | None = None,
    *,
    prev_data: dict[str, Any] | None = None,
    write_bundle: bool = False,
) -> dict[str, Any]:
    """Compile skeleton, MODULES.md, flows/*.md, interactive codemap.html, and optional CODEMAP_BUNDLE.md (#69)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    overview, narratives = load_narratives(out_dir)
    stale_list = stale_features or []

    resolved_prev = prev_data
    if resolved_prev is None:
        prev_file = out_dir / "codemap.prev.json"
        if prev_file.is_file():
            try:
                parsed = json.loads(prev_file.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    resolved_prev = parsed
            except (OSError, json.JSONDecodeError):
                resolved_prev = None

    view = _collect_unified_view(
        codemap_data,
        overview,
        narratives,
        stale_features=stale_list,
        prev_data=resolved_prev,
    )

    write_skeleton_md(view, stale_list, out_dir / "MODULES.skeleton.md")
    write_modules_md(view, out_dir)
    flows_dir = out_dir / "flows"
    flows_dir.mkdir(parents=True, exist_ok=True)
    active_flow_files = {f"{feat['key']}.md" for feat in view["features"]}
    for stale_md in flows_dir.glob("*.md"):
        if stale_md.name not in active_flow_files:
            stale_md.unlink(missing_ok=True)
    feats = view["features"]
    feature_names = {f["key"]: f.get("zh_name") or f["key"] for f in feats}
    for idx, feat in enumerate(feats):
        prev_feat = feats[idx - 1] if idx > 0 else None
        next_feat = feats[idx + 1] if idx + 1 < len(feats) else None
        write_feature_flow_md(
            feat,
            flows_dir / f"{feat['key']}.md",
            prev_feat=prev_feat,
            next_feat=next_feat,
            feature_names=feature_names,
        )
    write_viewer_html(view, out_dir / "codemap.html")
    if write_bundle:
        from export import export_markdown_bundle

        (out_dir / "CODEMAP_BUNDLE.md").write_text(export_markdown_bundle(out_dir), encoding="utf-8")
    return view
