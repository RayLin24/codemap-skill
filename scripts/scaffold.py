"""Deterministic narrative JSON scaffold generator from analyzed codemap.json facts.

Pre-grounds `_overview.json` and `<feature_key>.json` drafts with real source
file paths, line numbers, symbols, layers, DB tables, status constants, and
external dependencies so Agents and developers can focus on plain-language
business writing without hallucinating code references.

Generated files carry `"_draft": true` so `codemap.py status` and
`codemap.py validate --strict` distinguish unfinished scaffolds from finished
narratives.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


def _detect_tech_stack(codemap_data: dict[str, Any]) -> list[str]:
    """Infer coarse tech-stack & framework tags from analyzed file paths and repo manifests (#58)."""
    files: list[str] = []
    repo_paths: list[Path] = []
    if codemap_data.get("mode") == "fullstack":
        for side in ("frontend", "backend"):
            r = codemap_data.get(side) or {}
            files.extend((r.get("file_to_feature") or {}).keys())
            for m in (r.get("modules") or {}).values():
                files.extend(m.get("files") or [])
            if r.get("repo"):
                repo_paths.append(Path(r["repo"]))
        for f in (codemap_data.get("unified_features") or {}).values():
            files.extend(f.get("fe_files") or [])
            files.extend(f.get("be_files") or [])
            files.extend(f.get("files") or [])
    else:
        files.extend((codemap_data.get("file_to_feature") or {}).keys())
        for m in (codemap_data.get("modules") or {}).values():
            files.extend(m.get("files") or [])
        for f in (codemap_data.get("features") or {}).values():
            files.extend(f.get("files") or [])
        if codemap_data.get("repo"):
            repo_paths.append(Path(codemap_data["repo"]))

    suffixes = {Path(f).suffix.lower() for f in files if f}
    low_files = [f.replace("\\", "/").lower() for f in files if f]
    stack: list[str] = []

    def _add(tag: str) -> None:
        if tag not in stack:
            stack.append(tag)

    for ext, label in (
        (".vue", "Vue"),
        (".svelte", "Svelte"),
        (".tsx", "React / TypeScript"),
        (".jsx", "React"),
        (".ts", "TypeScript"),
        (".py", "Python"),
        (".java", "Java"),
        (".kt", "Kotlin"),
        (".go", "Go"),
        (".rs", "Rust"),
        (".rb", "Ruby"),
        (".php", "PHP"),
        (".cs", "C#"),
        (".graphql", "GraphQL"),
        (".gql", "GraphQL"),
        (".prisma", "Prisma"),
        (".sql", "SQL"),
    ):
        if ext in suffixes:
            _add(label)

    if any(f.endswith((".controller.ts", ".module.ts")) for f in low_files):
        _add("NestJS")
    if any(
        ("/app/api/" in f and f.endswith(("/route.ts", "/route.js")))
        or f.endswith(("/page.tsx", "/page.jsx", "/page.ts", "/page.js"))
        for f in low_files
    ):
        _add("Next.js")
    if any("src/main/java" in f or "src/main/kotlin" in f for f in low_files):
        _add("Spring Boot")
    if any(f.endswith("config/routes.rb") or ("app/controllers/" in f and f.endswith(".rb")) for f in low_files):
        _add("Ruby on Rails")
    if any(f.endswith("routes/api.php") or ("app/http/controllers/" in f and f.endswith(".php")) for f in low_files):
        _add("Laravel")
    if ".cs" in suffixes and any("controllers/" in f or f.endswith("program.cs") for f in low_files):
        _add("ASP.NET Core")
    if ".py" in suffixes and any(f.endswith(("urls.py", "manage.py", "wsgi.py")) for f in low_files):
        _add("Django")
    if any("schema.prisma" in f for f in low_files):
        _add("Prisma")
    if any("drizzle" in f for f in low_files):
        _add("Drizzle")

    # Lightweight inspection of root manifest files when repos are present on disk
    for rp in repo_paths:
        if not rp.is_dir():
            continue
        pkg = rp / "package.json"
        if pkg.is_file():
            try:
                raw_pkg = pkg.read_text(encoding="utf-8", errors="replace").lower()
                for token, label in (
                    ('"express"', "Express"),
                    ('"fastify"', "Fastify"),
                    ('"hono"', "Hono"),
                    ('"prisma"', "Prisma"),
                    ('"@prisma/client"', "Prisma"),
                    ('"drizzle-orm"', "Drizzle"),
                    ('"graphql"', "GraphQL"),
                    ('"@nestjs/core"', "NestJS"),
                    ('"next"', "Next.js"),
                    ('"nuxt"', "Nuxt"),
                    ('"@sveltejs/kit"', "SvelteKit"),
                ):
                    if token in raw_pkg:
                        _add(label)
            except OSError:
                pass
        for py_manifest in ("pyproject.toml", "requirements.txt"):
            pm = rp / py_manifest
            if pm.is_file():
                try:
                    raw_py = pm.read_text(encoding="utf-8", errors="replace").lower()
                    for token, label in (
                        ("fastapi", "FastAPI"),
                        ("django", "Django"),
                        ("flask", "Flask"),
                        ("litestar", "Litestar"),
                        ("strawberry", "GraphQL"),
                    ):
                        if token in raw_py:
                            _add(label)
                except OSError:
                    pass
        if (rp / "Cargo.toml").is_file():
            _add("Rust")
        if (rp / "Gemfile").is_file():
            _add("Ruby")
        if (rp / "composer.json").is_file():
            _add("PHP")
        if (rp / "prisma" / "schema.prisma").is_file():
            _add("Prisma")

    return stack


def _starter_sequence_mermaid(key_steps: list[dict[str, Any]]) -> str:
    """Build a valid starter sequenceDiagram when key_steps traverses 2+ architectural layers."""
    layer_alias = {
        "frontend": ("FE", "前端页面"),
        "fe_api": ("FEAPI", "前端请求"),
        "api": ("API", "后端接口"),
        "service": ("SVC", "业务服务"),
        "domain": ("DOM", "领域规则"),
        "db": ("DB", "数据库仓储"),
        "external": ("EXT", "外部服务"),
        "core": ("CORE", "基础支撑"),
    }
    ordered_parts: list[tuple[str, str]] = []
    seen_pids: set[str] = set()
    step_pids: list[tuple[str, str]] = []
    for st in key_steps[:6]:
        pid, plabel = layer_alias.get(str(st.get("layer") or "service"), ("SVC", "业务服务"))
        if pid not in seen_pids:
            seen_pids.add(pid)
            ordered_parts.append((pid, plabel))
        step_pids.append((pid, str(st.get("symbol") or Path(str(st.get("file") or "")).name or "处理")))
    if len(ordered_parts) < 2:
        return ""
    lines = ["sequenceDiagram"]
    for pid, plabel in ordered_parts:
        lines.append(f"  participant {pid} as {plabel}")
    emitted = 0
    for (p1, _), (p2, sym2) in zip(step_pids, step_pids[1:], strict=False):
        if p1 != p2:
            lines.append(f"  {p1}->>{p2}: {sym2}")
            emitted += 1
    if emitted == 0:
        lines.append(f"  {ordered_parts[0][0]}->>{ordered_parts[1][0]}: 发起请求")
    lines.append(f"  {ordered_parts[-1][0]}-->>{ordered_parts[0][0]}: 返回结果")
    return "\n".join(lines)


def _starter_state_mermaid(statuses: list[str]) -> str:
    clean = [re.sub(r"[^A-Za-z0-9_.-]+", "_", str(s)).strip("_") for s in statuses[:8]]
    clean = [c for c in clean if c]
    if len(clean) < 2:
        return ""
    lines = ["stateDiagram-v2", f"  [*] --> {clean[0]}"]
    for a, b in zip(clean, clean[1:], strict=False):
        lines.append(f"  {a} --> {b}")
    lines.append(f"  {clean[-1]} --> [*]")
    return "\n".join(lines)


def _walk_tree_steps(tree: dict[str, Any] | None, repo_tag: str, limit: int = 8) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    seen: set[tuple[str, int, str]] = set()

    def walk(node: dict[str, Any] | None) -> None:
        if not node or node.get("folded") or len(steps) >= limit:
            return
        sf = (node.get("file") or "").replace("\\", "/")
        ln = int(node.get("line") or 0)
        sym = str(node.get("symbol") or "")
        role = str(node.get("role") or "service")
        if role == "fe_support":
            role = "frontend"
        sig = (sf, ln, sym)
        if sf and sig not in seen:
            seen.add(sig)
            step: dict[str, Any] = {
                "title": f"TODO：说明 {sym or Path(sf).name} 的业务动作",
                "layer": role,
                "plain_desc": "TODO：用一句大白话说明这一步做了什么业务判断或数据处理。",
                "symbol": sym,
                "file": sf,
            }
            if ln > 0:
                step["line"] = ln
            if repo_tag:
                step["repo"] = repo_tag
            steps.append(step)
        for ch in node.get("children") or []:
            walk(ch)

    walk(tree)
    return steps


def _make_code_ref(file: str, line: int = 0, symbol: str = "", repo_tag: str = "", note: str = "") -> dict[str, Any]:
    ref: dict[str, Any] = {"file": file.replace("\\", "/")}
    if symbol:
        ref["symbol"] = symbol
    if line and line > 0:
        ref["line"] = int(line)
    if repo_tag:
        ref["repo"] = repo_tag
    if note:
        ref["note"] = note
    return ref


def build_overview_scaffold(codemap_data: dict[str, Any]) -> dict[str, Any]:
    """Build a draft `_overview.json` pre-populated with real layers and smells."""
    is_fs = codemap_data.get("mode") == "fullstack"
    layer_descs: dict[str, str] = {}
    smells: list[dict[str, str]] = []

    if is_fs:
        fe = codemap_data.get("frontend") or {}
        be = codemap_data.get("backend") or {}
        title = f"{be.get('repo_name', 'backend')} × {fe.get('repo_name', 'frontend')} 全栈代码图谱"
        for rdata in (fe, be):
            for lname in rdata.get("layers") or {}:
                layer_descs.setdefault(lname, "TODO：用一句大白话说明该层职责。")
            smells.extend(rdata.get("smells") or [])
    else:
        title = f"{codemap_data.get('repo_name', 'repo')} 代码图谱"
        for lname in codemap_data.get("layers") or {}:
            layer_descs.setdefault(lname, "TODO：用一句大白话说明该层职责。")
        smells.extend(codemap_data.get("smells") or [])

    return {
        "_draft": True,
        "title": title,
        "summary": "TODO：用 3 到 5 句大白话说明系统给谁用、解决什么核心业务问题、主要数据流如何运转。",
        "tech_stack": _detect_tech_stack(codemap_data),
        "layer_descriptions": layer_descs,
        "findings": [
            {"title": s.get("title", ""), "detail": s.get("detail", "")}
            for s in smells[:5]
            if isinstance(s, dict) and s.get("title")
        ],
    }


def _entry_to_step(entry: dict[str, Any], *, layer: str, title: str, desc: str, repo_tag: str) -> dict[str, Any]:
    step: dict[str, Any] = {
        "title": title,
        "layer": layer,
        "plain_desc": desc,
        "symbol": entry.get("handler") or "",
        "file": entry["file"],
    }
    if entry.get("line"):
        step["line"] = int(entry["line"])
    if repo_tag:
        step["repo"] = repo_tag
    return step


def build_feature_scaffold(key: str, feat: dict[str, Any], *, is_fullstack: bool, repo_role: str) -> dict[str, Any]:
    """Build a source-grounded draft `<feature_key>.json` from static analysis facts (#59, #60)."""
    zh_name = (feat.get("name_hints") or [key])[0]
    menu_group = (feat.get("menu_groups") or ["业务功能模块"])[0]
    be_tag = "be" if is_fullstack else ("fe" if repo_role == "frontend" else "")
    fe_tag = "fe" if is_fullstack else ""

    fe_pages = feat.get("fe_pages") or [c for c in feat.get("call_chains") or [] if c.get("kind") == "page"]
    be_apis = feat.get("be_apis") or [c for c in feat.get("call_chains") or [] if c.get("kind") == "api"]
    be_jobs = feat.get("be_jobs") or [c for c in feat.get("call_chains") or [] if c.get("kind") == "job"]
    be_graphql = feat.get("be_graphql") or [c for c in feat.get("call_chains") or [] if c.get("kind") == "graphql"]
    links = feat.get("fullstack_links") or []

    # Collect starter key_steps from full-stack link, API, GraphQL, or async job call tree
    key_steps: list[dict[str, Any]] = []
    if fe_pages:
        pg = fe_pages[0]
        if pg.get("file"):
            step: dict[str, Any] = {
                "title": f"TODO：进入{pg.get('title') or zh_name}页面",
                "layer": "frontend",
                "plain_desc": "TODO：说明用户在页面上做了什么操作。",
                "file": pg["file"],
            }
            if fe_tag:
                step["repo"] = fe_tag
            key_steps.append(step)

    best_link = max(links, key=lambda lk: len(_walk_tree_steps(lk.get("be_tree"), be_tag)), default=None)
    if best_link:
        if best_link.get("fe_file"):
            fe_step: dict[str, Any] = {
                "title": "TODO：前端发起业务请求",
                "layer": "fe_api",
                "plain_desc": "TODO：说明前端如何提交数据给后台。",
                "symbol": best_link.get("fe_handler") or "",
                "file": best_link["fe_file"],
            }
            if best_link.get("fe_line"):
                fe_step["line"] = int(best_link["fe_line"])
            if fe_tag:
                fe_step["repo"] = fe_tag
            key_steps.append(fe_step)
        key_steps.extend(_walk_tree_steps(best_link.get("be_tree"), be_tag, limit=6))
    elif be_apis:
        best_api = max(be_apis, key=lambda ep: len(_walk_tree_steps(ep.get("tree"), be_tag)), default=be_apis[0])
        tree_steps = _walk_tree_steps(best_api.get("tree"), be_tag, limit=6)
        if tree_steps:
            key_steps.extend(tree_steps)
        elif best_api.get("file"):
            key_steps.append(
                _entry_to_step(
                    best_api,
                    layer="api",
                    title="TODO：后台接收请求并处理",
                    desc="TODO：说明接口如何校验并处理该请求。",
                    repo_tag=be_tag,
                )
            )
    elif be_graphql:
        best_gql = max(be_graphql, key=lambda ep: len(_walk_tree_steps(ep.get("tree"), be_tag)), default=be_graphql[0])
        tree_steps = _walk_tree_steps(best_gql.get("tree"), be_tag, limit=6)
        if tree_steps:
            key_steps.extend(tree_steps)
        elif best_gql.get("file"):
            key_steps.append(
                _entry_to_step(
                    best_gql,
                    layer="api",
                    title="TODO：处理数据查询或变更请求",
                    desc="TODO：说明该数据操作如何校验入参并返回结果。",
                    repo_tag=be_tag,
                )
            )
    elif be_jobs:
        best_job = max(be_jobs, key=lambda ep: len(_walk_tree_steps(ep.get("tree"), be_tag)), default=be_jobs[0])
        tree_steps = _walk_tree_steps(best_job.get("tree"), be_tag, limit=6)
        if tree_steps:
            key_steps.extend(tree_steps)
        elif best_job.get("file"):
            key_steps.append(
                _entry_to_step(
                    best_job,
                    layer="service",
                    title="TODO：后台定时或异步触发任务",
                    desc="TODO：说明定时任务或消息消费者何时触发及处理内容。",
                    repo_tag=be_tag,
                )
            )

    # Also ground secondary GraphQL / async job entries when primary path was REST
    existing_step_files = {(st.get("file"), int(st.get("line") or 0)) for st in key_steps}
    if be_graphql and len(key_steps) < 7:
        g0 = be_graphql[0]
        if g0.get("file") and (g0["file"], int(g0.get("line") or 0)) not in existing_step_files:
            key_steps.append(
                _entry_to_step(
                    g0,
                    layer="api",
                    title="TODO：处理图查询或变更入口",
                    desc="TODO：说明该入口与常规接口的区别及处理逻辑。",
                    repo_tag=be_tag,
                )
            )
            existing_step_files.add((g0["file"], int(g0.get("line") or 0)))
    if be_jobs and len(key_steps) < 8:
        j0 = be_jobs[0]
        if j0.get("file") and (j0["file"], int(j0.get("line") or 0)) not in existing_step_files:
            key_steps.append(
                _entry_to_step(
                    j0,
                    layer="service",
                    title="TODO：后台异步或定时任务处理",
                    desc="TODO：说明该后台任务的触发时机与兜底逻辑。",
                    repo_tag=be_tag,
                )
            )

    # Build grounded flow starter steps from key_steps
    entry_codes = [
        _make_code_ref(st["file"], int(st.get("line") or 0), st.get("symbol", ""), st.get("repo", ""), "入口代码")
        for st in key_steps[:2]
        if st.get("file")
    ]
    core_codes = [
        _make_code_ref(st["file"], int(st.get("line") or 0), st.get("symbol", ""), st.get("repo", ""), "核心处理")
        for st in key_steps[2:4]
        if st.get("file")
    ]
    is_job_only = bool(be_jobs and not be_apis and not be_graphql and not fe_pages)
    flow: list[dict[str, Any]] = [
        {
            "actor": "system" if is_job_only else "user",
            "title": f"定时或异步触发{zh_name}" if is_job_only else f"发起{zh_name}操作",
            "desc": (
                "TODO：用大白话说明后台任务何时自动触发，以及先拉取了哪些待处理数据。"
                if is_job_only
                else "TODO：用大白话说明用户做了什么，系统先检查了什么。"
            ),
            "code": entry_codes,
        },
        {
            "actor": "system",
            "title": "执行核心业务处理并保存结果",
            "desc": "TODO：用大白话说明业务判断、数据变更和返回结果。",
            "code": core_codes or entry_codes,
        },
    ]
    if be_jobs and not is_job_only:
        j_first = be_jobs[0]
        job_codes = (
            [_make_code_ref(j_first["file"], int(j_first.get("line") or 0), j_first.get("handler", ""), be_tag, "异步任务")]
            if j_first.get("file")
            else []
        )
        flow.append(
            {
                "actor": "system",
                "title": "后台异步任务跟进处理",
                "desc": "TODO：说明异步任务或定时任务如何继续完成后续通知、汇总或补偿。",
                "code": job_codes,
            }
        )

    tables_list = [
        {
            "name": tbl,
            "ops": "/".join(ops) if isinstance(ops, list) else str(ops),
            "desc": "TODO：用一句话说明这张表存了什么业务数据。",
        }
        for tbl, ops in sorted((feat.get("tables") or {}).items())
    ]

    # Starter rules & glossary derived from detected statuses, tables, and externals (#60)
    statuses = feat.get("statuses") or []
    externals = feat.get("external_services") or []
    starter_rules: list[dict[str, Any]] = []
    starter_glossary: list[dict[str, str]] = []
    first_code = entry_codes[0] if entry_codes else None

    if statuses:
        rule_item: dict[str, Any] = {
            "title": "状态流转前置约束",
            "desc": "TODO：说明单据或任务在各状态之间允许的流转条件，以及非法状态时的拦截方式。",
        }
        if first_code:
            rule_item["code"] = first_code
        starter_rules.append(rule_item)
        for st_val in statuses[:3]:
            st_s = str(st_val).strip()
            if st_s:
                starter_glossary.append(
                    {"term": st_s, "plain": "TODO：用一句通俗中文解释该业务状态的含义。"}
                )
    elif tables_list:
        rule_item = {
            "title": "核心数据写入与一致性校验",
            "desc": "TODO：说明保存核心业务记录前的必填校验、幂等或并发保护规则。",
        }
        if first_code:
            rule_item["code"] = first_code
        starter_rules.append(rule_item)

    for ext in externals[:2]:
        ext_s = str(ext).strip()
        if ext_s and all(g["term"].lower() != ext_s.lower() for g in starter_glossary):
            starter_glossary.append(
                {"term": ext_s, "plain": "TODO：说明该外部能力在本模块中承担什么职责。"}
            )

    payload: dict[str, Any] = {
        "_draft": True,
        "zh_name": zh_name,
        "menu_group": menu_group,
        "roles": "业务人员、管理员",
        "one_liner": f"TODO：用一句话（不超过 50 字）说明「{zh_name}」帮谁解决什么问题。",
        "tldr": [
            f"干什么的：TODO：一句话说清「{zh_name}」的核心作用。",
            "怎么用：TODO：列出 3 到 5 个用户可感知的步骤。",
            "记住这一点：TODO：最关键的一条业务规则或限制。",
        ],
        "example": "TODO：举一个具体的人物与数字例子，把完整业务跑一遍。",
        "flow": flow,
        "rules": starter_rules,
        "pitfalls": [],
        "glossary": starter_glossary,
        "key_steps": key_steps,
        "tables": tables_list,
    }

    seq_mmd = _starter_sequence_mermaid(key_steps)
    if seq_mmd:
        payload["sequence_mermaid"] = seq_mmd

    if statuses:
        sm_obj: dict[str, Any] = {
            "states": [{"code": s, "desc": "TODO：说明该状态的业务含义"} for s in statuses[:12]],
        }
        sm_mmd = _starter_state_mermaid(statuses)
        if sm_mmd:
            sm_obj["mermaid"] = sm_mmd
        payload["state_machine"] = sm_obj

    if externals:
        payload["external_deps"] = list(externals)

    return payload


def generate_scaffolds(
    out_dir: Path,
    codemap_data: dict[str, Any],
    *,
    feature_filter: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Write starter draft narratives under `out_dir/narrative/` without clobbering existing ones."""
    nar_dir = out_dir / "narrative"
    nar_dir.mkdir(parents=True, exist_ok=True)
    is_fs = codemap_data.get("mode") == "fullstack"
    repo_role = str(codemap_data.get("repo_role") or "auto")
    features = (codemap_data.get("unified_features") if is_fs else codemap_data.get("features")) or {}

    created: list[str] = []
    skipped: list[str] = []

    if not feature_filter:
        ov_path = nar_dir / "_overview.json"
        if force or not ov_path.exists():
            ov_path.write_text(
                json.dumps(build_overview_scaffold(codemap_data), ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            created.append("_overview.json")
        else:
            skipped.append("_overview.json")

    if feature_filter:
        target_keys = [k for k in features if k.lower() == feature_filter.lower()]
        if not target_keys:
            raise SystemExit(
                f"feature {feature_filter!r} not found. Available: {', '.join(features) or 'none'}"
            )
    else:
        target_keys = list(features.keys())

    for key in target_keys:
        dest = nar_dir / f"{key}.json"
        if not force and dest.exists():
            skipped.append(dest.name)
            continue
        draft = build_feature_scaffold(key, features[key], is_fullstack=is_fs, repo_role=repo_role)
        dest.write_text(json.dumps(draft, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        created.append(dest.name)

    return {
        "narrative_dir": str(nar_dir),
        "created": created,
        "skipped": skipped,
    }
