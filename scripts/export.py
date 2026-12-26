"""Snapshot diffing, multi-format architecture exporters, and AI prompt packet builder.

Zero third-party dependencies (Python 3.10+ stdlib only):
- `compute_codemap_diff` / `format_diff_report`: compare two codemap.json snapshots.
- `export_openapi`: generate an OpenAPI 3.0.3 JSON specification from discovered endpoints.
- `export_dot`: generate a Graphviz DOT graph for features or layers.
- `export_mermaid`: generate standalone Mermaid diagrams (features / layers / tables).
- `export_csv`: generate RFC 4180 CSV inventories (features / endpoints / tables).
- `export_sarif`: generate SARIF 2.1.0 diagnostics from smells & narrative validation issues.
- `export_markdown_bundle`: merge MODULES.md + flows/*.md into a single Markdown document.
- `build_prompt_packets`: generate source-grounded, parallel-subagent narrative prompt packets.
"""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path
from typing import Any

from callgraph import compute_health_score
from render import format_tree_lines, load_narratives, mermaid_id


def _features_map(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    if data.get("mode") == "fullstack":
        return data.get("unified_features") or {}
    return data.get("features") or {}


def _all_smells(data: dict[str, Any]) -> list[dict[str, Any]]:
    if data.get("mode") == "fullstack":
        return list((data.get("backend") or {}).get("smells") or []) + list(
            (data.get("frontend") or {}).get("smells") or []
        )
    return list(data.get("smells") or [])


def _collect_endpoints(data: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str, int]] = set()
    for fk, f in sorted(_features_map(data).items()):
        apis = f.get("be_apis") or [c for c in f.get("call_chains", []) if c.get("kind") == "api"]
        for ep in apis:
            meth = (ep.get("method") or "ANY").upper()
            path = ep.get("full_path") or ep.get("path") or ""
            ef = ep.get("file") or ""
            ln = int(ep.get("line") or 0)
            sig = (fk, meth, path, ef, ln)
            if sig in seen:
                continue
            seen.add(sig)
            out.append(
                {
                    "feature": fk,
                    "method": meth,
                    "path": path,
                    "handler": ep.get("handler") or "",
                    "summary": ep.get("summary") or "",
                    "file": ef,
                    "line": ln,
                    "tables": sorted((ep.get("tables") or {}).keys()),
                }
            )
    return out


def _collect_entries_by_kind(data: dict[str, Any], kind: str) -> set[str]:
    out: set[str] = set()
    key_map = {"job": "be_jobs", "graphql": "be_graphql", "page": "fe_pages"}
    for fk, f in _features_map(data).items():
        items = f.get(key_map.get(kind, "")) or [c for c in f.get("call_chains", []) if c.get("kind") == kind]
        for item in items:
            if kind == "page":
                out.add(f"{fk}:{item.get('path') or item.get('file')}")
            else:
                out.add(f"{fk}:{(item.get('method') or '').upper()} {item.get('full_path') or item.get('path')}")
    return out


def _collect_tables(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    tbls: dict[str, dict[str, Any]] = {}
    for fk, f in sorted(_features_map(data).items()):
        for tname, ops in (f.get("tables") or {}).items():
            rec = tbls.setdefault(tname, {"name": tname, "features": [], "ops": set()})
            if fk not in rec["features"]:
                rec["features"].append(fk)
            for op in ops:
                rec["ops"].add(str(op))
    return {
        k: {"name": k, "features": sorted(v["features"]), "ops": "/".join(sorted(v["ops"])) or "R/W"}
        for k, v in sorted(tbls.items())
    }


def compute_codemap_diff(prev: dict[str, Any], curr: dict[str, Any]) -> dict[str, Any]:
    """Compare two codemap.json snapshots and return structured architectural deltas (#31)."""
    prev_feats = set(_features_map(prev).keys())
    curr_feats = set(_features_map(curr).keys())

    prev_eps = {f"{e['method']} {e['path']}" for e in _collect_endpoints(prev)}
    curr_eps = {f"{e['method']} {e['path']}" for e in _collect_endpoints(curr)}

    prev_pages = _collect_entries_by_kind(prev, "page")
    curr_pages = _collect_entries_by_kind(curr, "page")

    prev_jobs = _collect_entries_by_kind(prev, "job")
    curr_jobs = _collect_entries_by_kind(curr, "job")

    prev_gql = _collect_entries_by_kind(prev, "graphql")
    curr_gql = _collect_entries_by_kind(curr, "graphql")

    prev_tables = set(_collect_tables(prev).keys())
    curr_tables = set(_collect_tables(curr).keys())

    prev_smells = {f"[{s.get('kind', '')}] {s.get('title', '')}" for s in _all_smells(prev)}
    curr_smells = {f"[{s.get('kind', '')}] {s.get('title', '')}" for s in _all_smells(curr)}

    prev_hs = (prev.get("health_score") or compute_health_score(prev)).get("score", 100)
    curr_hs = (curr.get("health_score") or compute_health_score(curr)).get("score", 100)

    def _delta(old_s: set[str], new_s: set[str]) -> dict[str, list[str]]:
        return {"added": sorted(new_s - old_s), "removed": sorted(old_s - new_s)}

    changes = {
        "features": _delta(prev_feats, curr_feats),
        "endpoints": _delta(prev_eps, curr_eps),
        "pages": _delta(prev_pages, curr_pages),
        "jobs": _delta(prev_jobs, curr_jobs),
        "graphql": _delta(prev_gql, curr_gql),
        "tables": _delta(prev_tables, curr_tables),
        "smells": _delta(prev_smells, curr_smells),
    }
    has_changes = any(v["added"] or v["removed"] for v in changes.values()) or (curr_hs != prev_hs)
    return {
        "has_changes": has_changes,
        "prev_generated_at": prev.get("generated_at", ""),
        "curr_generated_at": curr.get("generated_at", ""),
        "health_score": {
            "prev": prev_hs,
            "curr": curr_hs,
            "delta": curr_hs - prev_hs,
        },
        "changes": changes,
    }


def format_diff_report(diff: dict[str, Any]) -> str:
    """Format a codemap architectural diff into readable text/Markdown (#32)."""
    hs = diff.get("health_score") or {}
    delta = int(hs.get("delta", 0))
    sign = f"+{delta}" if delta > 0 else str(delta)
    lines = [
        f"CODEMAP DIFF  ({diff.get('prev_generated_at') or '-'} -> {diff.get('curr_generated_at') or '-'})",
        f"  Health Score: {hs.get('prev', '-')} -> {hs.get('curr', '-')} ({sign})",
    ]
    if not diff.get("has_changes"):
        lines.append("  No architectural changes detected.")
        return "\n".join(lines)

    labels = [
        ("features", "Features"),
        ("endpoints", "API Endpoints"),
        ("pages", "Frontend Pages"),
        ("jobs", "Async Jobs"),
        ("graphql", "GraphQL Ops"),
        ("tables", "DB Tables"),
        ("smells", "Arch Smells"),
    ]
    changes = diff.get("changes") or {}
    for key, label in labels:
        bucket = changes.get(key) or {}
        added = bucket.get("added") or []
        removed = bucket.get("removed") or []
        if not added and not removed:
            continue
        lines.append(f"  {label}: +{len(added)} / -{len(removed)}")
        for item in added[:12]:
            lines.append(f"    + {item}")
        for item in removed[:12]:
            lines.append(f"    - {item}")
    return "\n".join(lines)


def export_openapi(codemap_data: dict[str, Any], *, title: str = "") -> dict[str, Any]:
    """Generate an OpenAPI 3.0.3 JSON document from statically discovered backend endpoints (#33)."""
    repo_title = title or (
        (codemap_data.get("backend") or {}).get("repo_name")
        if codemap_data.get("mode") == "fullstack"
        else codemap_data.get("repo_name")
    ) or "CodeMap API"

    paths: dict[str, dict[str, Any]] = {}
    valid_oas_methods = {"get", "post", "put", "delete", "patch", "head", "options"}
    for ep in _collect_endpoints(codemap_data):
        raw_path = ep["path"] or "/"
        # Convert :id or <int:id> into OpenAPI {id} path template syntax
        oas_path = re.sub(r"<(?:[A-Za-z_]\w*:)?([A-Za-z_]\w*)>", r"{\1}", raw_path)
        oas_path = re.sub(r"/:([A-Za-z_]\w*)", r"/{\1}", oas_path)
        if not oas_path.startswith("/"):
            oas_path = "/" + oas_path
        meth = ep["method"].lower()
        if meth not in valid_oas_methods:
            meth = "post"
        params = [
            {
                "name": pname,
                "in": "path",
                "required": True,
                "schema": {"type": "string"},
            }
            for pname in dict.fromkeys(re.findall(r"\{([A-Za-z_]\w*)\}", oas_path))
        ]
        op_id = re.sub(r"[^A-Za-z0-9_]+", "_", f"{ep['feature']}_{meth}_{ep['handler'] or oas_path}").strip("_")
        op_obj: dict[str, Any] = {
            "tags": [ep["feature"]],
            "summary": ep["summary"] or ep["handler"] or f"{meth.upper()} {oas_path}",
            "description": f"Source: {ep['file']}:{ep['line']}" + (
                f" | Tables: {', '.join(ep['tables'])}" if ep["tables"] else ""
            ),
            "operationId": op_id,
            "responses": {"200": {"description": "OK"}},
        }
        if params:
            op_obj["parameters"] = params
        paths.setdefault(oas_path, {})[meth] = op_obj

    return {
        "openapi": "3.0.3",
        "info": {
            "title": repo_title,
            "version": "1.0.0",
            "description": "Statically extracted OpenAPI 3.0 skeleton generated by codemap-skill.",
        },
        "paths": dict(sorted(paths.items())),
    }


def _dot_id(token: str) -> str:
    return "n_" + re.sub(r"[^A-Za-z0-9_]", "_", token)


def _dot_label(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def export_dot(codemap_data: dict[str, Any], *, scope: str = "features") -> str:
    """Export feature or layer dependencies as Graphviz DOT (#34)."""
    lines = ['digraph CodeMap {', '  rankdir=LR;', '  node [shape=box, style="rounded,filled", fillcolor="#eef2ff", fontname="Helvetica"];']
    if scope == "layers":
        layers_list: list[tuple[str, dict[str, Any]]] = []
        if codemap_data.get("mode") == "fullstack":
            for side, key in (("BE", "backend"), ("FE", "frontend")):
                for ln, ls in sorted(((codemap_data.get(key) or {}).get("layers") or {}).items()):
                    layers_list.append((f"{side}:{ln}", ls))
        else:
            for ln, ls in sorted((codemap_data.get("layers") or {}).items()):
                layers_list.append((ln, ls))
        for lname, lstat in layers_list:
            lbl = _dot_label(f"{lname} ({lstat.get('file_count', 0)} files)")
            lines.append(f'  {_dot_id(lname)} [label="{lbl}"];')
        known = {ln for ln, _ in layers_list}
        for lname, lstat in layers_list:
            prefix = lname.split(":", 1)[0] + ":" if ":" in lname else ""
            for dep, cnt in sorted((lstat.get("depends_on") or {}).items()):
                dst = f"{prefix}{dep}" if prefix and f"{prefix}{dep}" in known else dep
                if dst in known and dst != lname:
                    lines.append(f'  {_dot_id(lname)} -> {_dot_id(dst)} [label="{cnt}"];')
    else:
        feats = _features_map(codemap_data)
        for fk, fstat in sorted(feats.items()):
            fcnt = len(fstat.get("be_files") or []) + len(fstat.get("fe_files") or []) if codemap_data.get("mode") == "fullstack" else int(fstat.get("file_count", len(fstat.get("files") or [])))
            lbl = _dot_label(f"{fk} ({fcnt} files)")
            lines.append(f'  {_dot_id(fk)} [label="{lbl}"];')
        for fk, fstat in sorted(feats.items()):
            for dep, cnt in sorted((fstat.get("depends_on") or {}).items()):
                if dep in feats and dep != fk:
                    lines.append(f'  {_dot_id(fk)} -> {_dot_id(dep)} [label="{cnt}"];')
    lines.append("}")
    return "\n".join(lines) + "\n"


def export_mermaid(codemap_data: dict[str, Any], *, scope: str = "features") -> str:
    """Export standalone Mermaid diagram for features, layers, or tables (#35)."""
    lines = ["graph LR"]
    if scope == "layers":
        pairs: list[tuple[str, str, int]] = []
        if codemap_data.get("mode") == "fullstack":
            for side, key in (("BE", "backend"), ("FE", "frontend")):
                lyrs = (codemap_data.get(key) or {}).get("layers") or {}
                for ln, ls in sorted(lyrs.items()):
                    for dep, cnt in sorted((ls.get("depends_on") or {}).items()):
                        if dep in lyrs and dep != ln:
                            pairs.append((f"{side}:{ln}", f"{side}:{dep}", int(cnt)))
        else:
            lyrs = codemap_data.get("layers") or {}
            for ln, ls in sorted(lyrs.items()):
                for dep, cnt in sorted((ls.get("depends_on") or {}).items()):
                    if dep in lyrs and dep != ln:
                        pairs.append((ln, dep, int(cnt)))
        for src, dst, cnt in sorted(pairs, key=lambda x: (-x[2], x[0], x[1]))[:40]:
            lines.append(f'  {mermaid_id(src)}["{src}"] -->|{cnt}| {mermaid_id(dst)}["{dst}"]')
    elif scope == "tables":
        tbls = _collect_tables(codemap_data)
        for tname, trec in list(tbls.items())[:40]:
            tid = mermaid_id(f"tbl_{tname}")
            for fk in trec["features"]:
                lines.append(f'  {mermaid_id(fk)}["{fk}"] -->|"{trec["ops"]}"| {tid}[("{tname}")]')
    else:
        feats = _features_map(codemap_data)
        edges: list[tuple[str, str, int]] = []
        for fk, fstat in feats.items():
            for dep, cnt in (fstat.get("depends_on") or {}).items():
                if dep in feats and dep != fk:
                    edges.append((fk, dep, int(cnt)))
        for src, dst, cnt in sorted(edges, key=lambda x: (-x[2], x[0], x[1]))[:40]:
            lines.append(f'  {mermaid_id(src)}["{src}"] -->|{cnt}| {mermaid_id(dst)}["{dst}"]')
        if not edges:
            for fk in sorted(feats.keys()):
                lines.append(f'  {mermaid_id(fk)}["{fk}"]')
    return "\n".join(lines) + "\n"


def export_csv(codemap_data: dict[str, Any], *, kind: str = "endpoints") -> str:
    """Export RFC 4180 CSV inventory of features, endpoints, or tables (#36)."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    if kind == "tables":
        writer.writerow(["table", "ops", "features"])
        for tname, trec in _collect_tables(codemap_data).items():
            writer.writerow([tname, trec["ops"], ";".join(trec["features"])])
    elif kind == "features":
        writer.writerow(["feature", "files", "apis", "pages", "jobs", "graphql", "tables", "fan_in", "fan_out", "instability", "max_call_depth"])
        is_fs = codemap_data.get("mode") == "fullstack"
        for fk, f in sorted(_features_map(codemap_data).items()):
            fcnt = len(f.get("be_files") or []) + len(f.get("fe_files") or []) if is_fs else len(f.get("files") or [])
            apis = len(f.get("be_apis") or [c for c in f.get("call_chains", []) if c.get("kind") == "api"])
            pages = len(f.get("fe_pages") or [c for c in f.get("call_chains", []) if c.get("kind") == "page"])
            jobs = len(f.get("be_jobs") or [c for c in f.get("call_chains", []) if c.get("kind") == "job"])
            gql = len(f.get("be_graphql") or [c for c in f.get("call_chains", []) if c.get("kind") == "graphql"])
            coup = f.get("coupling") or {}
            writer.writerow([
                fk,
                fcnt,
                apis,
                pages,
                jobs,
                gql,
                len(f.get("tables") or {}),
                coup.get("fan_in", len(f.get("used_by") or {})),
                coup.get("fan_out", len(f.get("depends_on") or {})),
                coup.get("instability", 0.0),
                coup.get("max_call_depth", 0),
            ])
    else:
        writer.writerow(["feature", "method", "path", "handler", "file", "line", "tables", "summary"])
        for ep in _collect_endpoints(codemap_data):
            writer.writerow([
                ep["feature"],
                ep["method"],
                ep["path"],
                ep["handler"],
                ep["file"],
                ep["line"],
                ";".join(ep["tables"]),
                ep["summary"],
            ])
    return buf.getvalue()


def export_sarif(
    codemap_data: dict[str, Any],
    *,
    validation_report: dict[str, Any] | None = None,
    tool_version: str = "1.3.0",
) -> dict[str, Any]:
    """Export architecture smells & narrative validation issues as SARIF 2.1.0 (#37)."""
    rules_map: dict[str, dict[str, Any]] = {}
    results: list[dict[str, Any]] = []

    def _add_rule(rule_id: str, short_desc: str) -> None:
        if rule_id not in rules_map:
            rules_map[rule_id] = {
                "id": rule_id,
                "name": rule_id,
                "shortDescription": {"text": short_desc},
            }

    for sm in _all_smells(codemap_data):
        kind = str(sm.get("kind") or "arch_smell")
        rid = f"codemap/arch/{kind}"
        _add_rule(rid, f"Architecture smell: {kind}")
        title = str(sm.get("title") or kind)
        detail = str(sm.get("detail") or "")
        # Extract file URI if mentioned in god_file title
        uri = "codemap.json"
        if kind == "god_file" and "：" in title:
            uri = title.split("：", 1)[-1].strip()
        results.append(
            {
                "ruleId": rid,
                "level": "warning",
                "message": {"text": f"{title}: {detail}" if detail else title},
                "locations": [{"physicalLocation": {"artifactLocation": {"uri": uri}}}],
            }
        )

    if validation_report:
        for iss in validation_report.get("issues") or []:
            lvl = "error" if iss.get("level") == "error" else "warning"
            rid = f"codemap/narrative/{lvl}"
            _add_rule(rid, f"Narrative validation {lvl}")
            fname = str(iss.get("file") or "narrative")
            field = str(iss.get("field") or "")
            msg = str(iss.get("message") or "")
            results.append(
                {
                    "ruleId": rid,
                    "level": lvl,
                    "message": {"text": f"[{field}] {msg}" if field else msg},
                    "locations": [{"physicalLocation": {"artifactLocation": {"uri": f".codemap/narrative/{fname}"}}}],
                }
            )

    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "codemap",
                        "version": tool_version,
                        "rules": [rules_map[k] for k in sorted(rules_map)],
                    }
                },
                "results": results,
            }
        ],
    }


def export_markdown_bundle(out_dir: Path) -> str:
    """Merge MODULES.md and all flows/*.md into a single self-contained Markdown bundle (#38)."""
    parts: list[str] = []
    mod_md = out_dir / "MODULES.md"
    if mod_md.is_file():
        parts.append(mod_md.read_text(encoding="utf-8").strip())
    flows_dir = out_dir / "flows"
    if flows_dir.is_dir():
        for flow_file in sorted(flows_dir.glob("*.md")):
            parts.append(f"\n---\n\n<!-- flow: {flow_file.name} -->\n\n" + flow_file.read_text(encoding="utf-8").strip())
    if not parts:
        return "# CodeMap Bundle\n\nNo rendered Markdown artifacts found. Run `codemap.py render` first.\n"
    return "\n\n".join(parts).rstrip() + "\n"


def build_prompt_packets(
    codemap_data: dict[str, Any],
    out_dir: Path,
    *,
    feature_filter: str | None = None,
    batch_size: int = 4,
    missing_only: bool = False,
) -> dict[str, Any]:
    """Generate source-grounded AI subagent prompt packets for parallel narrative authoring (#39)."""
    _, nars = load_narratives(out_dir)
    is_fs = codemap_data.get("mode") == "fullstack"
    feats = _features_map(codemap_data)
    selected_keys = sorted(feats.keys())
    if feature_filter:
        q = feature_filter.strip().lower()
        selected_keys = [k for k in selected_keys if k.lower() == q or q in k.lower()]
    if missing_only:
        selected_keys = [
            k for k in selected_keys if k not in nars or bool((nars.get(k) or {}).get("_draft") is True)
        ]

    bsize = max(1, int(batch_size or 4))
    packets: list[dict[str, Any]] = []
    repo_info = (
        f"FE={codemap_data['frontend']['repo']} | BE={codemap_data['backend']['repo']}"
        if is_fs
        else f"REPO={codemap_data.get('repo', '')}"
    )

    for idx in range(0, len(selected_keys), bsize):
        batch = selected_keys[idx : idx + bsize]
        lines = [
            f"# CodeMap 精讲任务包 #{len(packets) + 1}（共 {len(batch)} 个模块）",
            f"- 仓库根目录：{repo_info}",
            f"- 落盘目录：`{out_dir / 'narrative'}`（每个模块写入独立的 `<feature_key>.json`）",
            "- 写作铁律：只写实际读过的源码事实；业务说明用通俗中文短句，禁止出现函数名/表名/接口路径；技术锚点写在 `code` / `key_steps` / `tables`；写完删除 `_draft` 字段。",
            "",
        ]
        for fk in batch:
            f = feats[fk]
            f_files = (list(f.get("be_files") or []) + list(f.get("fe_files") or [])) if is_fs else list(f.get("files") or [])
            tables = sorted((f.get("tables") or {}).keys())
            statuses = f.get("statuses") or []
            externals = f.get("external_services") or []
            lines.append(f"## 模块 `{fk}`")
            lines.append(f"- 涉及文件（{len(f_files)}）：" + ", ".join(f"`{p}`" for p in f_files[:12]))
            if tables:
                lines.append("- 数据库表：" + ", ".join(f"`{t}`" for t in tables[:12]))
            if statuses:
                lines.append("- 状态常量：" + ", ".join(f"`{s}`" for s in statuses[:12]))
            if externals:
                lines.append("- 外部能力：" + "、".join(externals))
            apis = f.get("be_apis") or [c for c in f.get("call_chains", []) if c.get("kind") in ("api", "job", "graphql")]
            if apis:
                lines.append("- 核心入口与调用树：")
                for ep in apis[:6]:
                    lines.append(f"  - `{ep.get('method', '')} {ep.get('full_path') or ep.get('path', '')}` ({ep.get('file', '')}:{ep.get('line', 0)})")
                    for tl in format_tree_lines(ep.get("tree"), max_lines=6):
                        lines.append(f"    {tl}")
            lines.append("")
        packets.append(
            {
                "batch_index": len(packets) + 1,
                "features": batch,
                "prompt": "\n".join(lines).rstrip() + "\n",
            }
        )

    return {
        "out_dir": str(out_dir),
        "total_features": len(selected_keys),
        "batch_size": bsize,
        "packet_count": len(packets),
        "packets": packets,
    }
