"""codemap CLI — Global Code Map, Full-Stack Call Chain & Beginner Business Guide Engine.

Subcommands:
  analyze  [repo]   Extract AST, prune ghost edges, detect full-stack pair, build call
                    trees & DB table map, write .codemap/ (auto-adds .git/info/exclude).
  render   [repo]   Compile MODULES.md, flows/*.md, and interactive codemap.html from
                    codemap.json + narrative/*.json.
  list     [repo]   List all discovered features with counts, narrative status & staleness.
  search   <query>  Search across features, pages, APIs, call-tree symbols, files & tables.
  stats    [repo]   Summarize architecture metrics, layers, coverage & smells.
  check    [repo]   Combined CI gate running status + validate in a single command.
  clean    [repo]   Remove regenerable outputs (never touches narrative/*.json).
  trace    <query>  Print Entry-to-Sink call trees & DB sinks matching a feature/URL/symbol.
  impact   <symbol> Reverse blast-radius lookup up to APIs, DB tables & frontend pages.
  status   [repo]   Check graph freshness, narrative progress, and changed/stale features.
  validate [repo]   Validate narrative/*.json schema, Mermaid headers, and cited file:line refs.
  scaffold [repo]   Generate source-grounded draft narrative/*.json scaffolds from codemap.json.
  doctor   [repo]   Check Python, uvx, git, Node, Chrome, assets, and optional repo readiness.
  map      [repo]   Build an xfg three-pane HTML map from codemap.json + narrative.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

# Ensure sibling modules import cleanly regardless of caller CWD
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from callgraph import (  # noqa: E402
    DEFAULT_EXCLUDES,
    analyze_single_repo,
    build_graphify_ast,
    detect_sibling_pair,
    ensure_git_exclude,
    git_changed_files_since,
    link_fullstack_repos,
    query_impact,
)
from render import format_tree_lines, load_narratives, render_all  # noqa: E402


def _skill_version() -> str:
    manifest = SCRIPT_DIR.parent / "manifest.json"
    if manifest.is_file():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            ver = str(data.get("version") or "").strip()
            if ver:
                return ver
        except (OSError, json.JSONDecodeError):
            pass
    return "1.0.0"


def resolve_out_dir(repo: Path, explicit_out: str | None, outside: bool) -> Path:
    if explicit_out:
        return Path(explicit_out).resolve()
    if outside:
        return (repo.parent / ".codemap" / repo.name).resolve()
    return (repo / ".codemap").resolve()


def _load_codemap_json(out_dir: Path) -> dict[str, Any]:
    """Load codemap.json with clear diagnostics when missing or corrupt."""
    cm_path = out_dir / "codemap.json"
    if not cm_path.exists():
        raise SystemExit(f"codemap.json not found under {out_dir}; run `analyze` first")
    try:
        data = json.loads(cm_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"failed to parse {cm_path}: {exc}. Re-run `analyze --force`.") from exc
    if not isinstance(data, dict):
        raise SystemExit(f"invalid codemap.json root in {cm_path}: expected JSON object")
    return data


def compute_stale_features(prev_data: dict[str, Any] | None, cur_data: dict[str, Any]) -> list[str]:
    """Identify which features have source file changes since the previous codemap run."""
    if not prev_data:
        return []

    def changed_features_for(prev_r: dict[str, Any], cur_r: dict[str, Any]) -> set[str]:
        found: set[str] = set()
        prev_commit = (prev_r.get("git") or {}).get("full_commit") or (prev_r.get("git") or {}).get("commit") or ""
        changed = git_changed_files_since(Path(cur_r["repo"]), prev_commit)
        f2f = cur_r.get("file_to_feature") or {}
        for cf in changed:
            fk = f2f.get(cf)
            if fk:
                found.add(fk)
        return found

    if prev_data.get("mode") == "fullstack" and cur_data.get("mode") == "fullstack":
        be_stale = changed_features_for(prev_data["backend"], cur_data["backend"])
        fe_stale = changed_features_for(prev_data["frontend"], cur_data["frontend"])
        mapped: set[str] = set()
        for uk, u in (cur_data.get("unified_features") or {}).items():
            if u.get("be_key") in be_stale or u.get("fe_key") in fe_stale:
                mapped.add(uk)
        return sorted(mapped)
    elif prev_data.get("mode") != "fullstack" and cur_data.get("mode") != "fullstack":
        return sorted(changed_features_for(prev_data, cur_data))
    return []


def cmd_analyze(args: argparse.Namespace) -> None:
    repo = Path(args.repo).resolve()
    if not repo.is_dir():
        raise SystemExit(f"repo not found: {repo}")

    out_dir = resolve_out_dir(repo, args.out, args.outside)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "narrative").mkdir(exist_ok=True)
    excludes = ([] if args.no_default_excludes else list(DEFAULT_EXCLUDES)) + list(args.exclude)

    prev_path = out_dir / "codemap.json"
    prev_data = None
    if prev_path.exists():
        try:
            prev_data = json.loads(prev_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            prev_data = None

    fe_repo: Path | None = Path(args.frontend).resolve() if args.frontend else None
    be_repo: Path | None = Path(args.backend).resolve() if args.backend else None
    if not args.single and not (fe_repo and be_repo):
        det_fe, det_be = detect_sibling_pair(repo)
        if det_fe and det_be:
            fe_repo = fe_repo or det_fe
            be_repo = be_repo or det_be

    # Ensure .codemap/ is silently excluded in .git/info/exclude (zero git pollution!)
    if not args.outside:
        if ensure_git_exclude(repo, ".codemap/"):
            print(f"[git-exclude] added .codemap/ to {repo.name}/.git/info/exclude")

    if fe_repo and be_repo and fe_repo.is_dir() and be_repo.is_dir():
        print(f"[fullstack] detected pair: FE={fe_repo.name}  <-->  BE={be_repo.name}")
        fe_graph_root = out_dir / "graphs" / "frontend"
        be_graph_root = out_dir / "graphs" / "backend"
        fe_graph_root.mkdir(parents=True, exist_ok=True)
        be_graph_root.mkdir(parents=True, exist_ok=True)

        if not args.skip_graphify:
            print(f"[1/2] AST scanning frontend: {fe_repo.name} ...")
            build_graphify_ast(fe_repo, fe_graph_root, excludes, args.force)
            print(f"[2/2] AST scanning backend:  {be_repo.name} ...")
            build_graphify_ast(be_repo, be_graph_root, excludes, args.force)

        fe_data = analyze_single_repo(fe_repo, fe_graph_root / "graphify-out", max_files=args.max_files, excludes=excludes, repo_role="frontend")
        be_data = analyze_single_repo(be_repo, be_graph_root / "graphify-out", max_files=args.max_files, excludes=excludes, repo_role="backend")
        codemap_data = link_fullstack_repos(fe_data, be_data)
    else:
        graph_root = out_dir / "graphs" / "repo"
        graph_root.mkdir(parents=True, exist_ok=True)
        if not args.skip_graphify:
            print(f"[AST] scanning {repo.name} ...")
            build_graphify_ast(repo, graph_root, excludes, args.force)
        codemap_data = analyze_single_repo(repo, graph_root / "graphify-out", max_files=args.max_files, excludes=excludes)

    stale_features = compute_stale_features(prev_data, codemap_data)
    codemap_data["stale_features"] = stale_features

    prev_path.write_text(json.dumps(codemap_data, ensure_ascii=False, indent=1), encoding="utf-8")
    view = render_all(codemap_data, out_dir, stale_features=stale_features)

    m = view["metrics"]
    missing = [f["key"] for f in view["features"] if not f["has_narrative"]]
    print(
        f"OK  mode={view['mode']} features={m['features']} files={m['code_files']} "
        f"matched_routes={m['matched_routes']} tables={m['tables']} pruned_ghosts={m['pruned_ghosts']}"
    )
    print(f"out: {out_dir}")
    print(f"  viewer:   {out_dir / 'codemap.html'}")
    print(f"  guide:    {out_dir / 'MODULES.md'}")
    print(f"  skeleton: {out_dir / 'MODULES.skeleton.md'}")
    print(f"  missing_narratives ({len(missing)}): {', '.join(missing[:25]) or 'none'}")
    if stale_features:
        print(f"  stale_features ({len(stale_features)}): {', '.join(stale_features)}")


def cmd_render(args: argparse.Namespace) -> None:
    repo = Path(args.repo).resolve()
    out_dir = resolve_out_dir(repo, args.out, args.outside)
    codemap_data = _load_codemap_json(out_dir)
    view = render_all(codemap_data, out_dir, stale_features=codemap_data.get("stale_features", []))
    done_cnt = sum(1 for f in view["features"] if f["has_narrative"])
    print(f"RENDERED  narratives={done_cnt}/{len(view['features'])}")
    print(f"  {out_dir / 'MODULES.md'}")
    print(f"  {out_dir / 'codemap.html'}")
    print(f"  {out_dir / 'flows'} ({len(view['features'])} files)")
    if args.map:
        cmd_map_from(repo, out_dir, scenario=args.scenario, feature=args.feature, baseline=args.baseline, current=args.current, force=True)


def cmd_map_from(
    repo: Path,
    out_dir: Path,
    *,
    scenario: str,
    feature: str | None,
    baseline: str | None,
    current: str,
    force: bool,
    data_file: str | None = None,
    slug: str | None = None,
    as_json: bool = False,
) -> dict[str, Any]:
    from xfg_map import generate

    result = generate(
        repo,
        out_dir,
        scenario=scenario,
        feature=feature,
        baseline=baseline,
        current=current,
        data_file=Path(data_file).resolve() if data_file else None,
        force=force,
        slug=slug,
    )
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return result
    print(f"XFG_MAP scenario={result['scenario']} slug={result['slug']}")
    print(f"  json: {result['json']}")
    if result.get("html"):
        print(f"  html: {result['html']}")
    print(f"  dir:  {result['dir']}")
    return result


def cmd_map(args: argparse.Namespace) -> None:
    repo = Path(args.repo).resolve()
    out_dir = resolve_out_dir(repo, args.out, args.outside)
    cmd_map_from(
        repo,
        out_dir,
        scenario=args.scenario,
        feature=args.feature,
        baseline=args.baseline,
        current=args.current,
        force=args.force,
        data_file=args.data,
        slug=args.slug,
        as_json=getattr(args, "json", False),
    )


def _walk_tree_nodes(node: dict[str, Any] | None, out: list[dict[str, Any]], depth: int = 0) -> None:
    if not isinstance(node, dict) or depth > 8:
        return
    out.append(node)
    for child in node.get("children") or []:
        _walk_tree_nodes(child, out, depth + 1)


def cmd_list(args: argparse.Namespace) -> None:
    repo = Path(args.repo).resolve()
    out_dir = resolve_out_dir(repo, args.out, args.outside)
    data = _load_codemap_json(out_dir)
    _, nars = load_narratives(out_dir)
    is_fs = data.get("mode") == "fullstack"
    features = data["unified_features"] if is_fs else data["features"]
    stale_set = set(compute_stale_features(data, data))

    rows: list[dict[str, Any]] = []
    for k, f in features.items():
        nar = nars.get(k) or {}
        is_draft = bool(nar.get("_draft") is True)
        status = "draft" if is_draft else ("ready" if nar else "missing")
        zh_name = str(nar.get("zh_name") or (f.get("name_hints") or [k])[0])
        menu_group = str(nar.get("menu_group") or (f.get("menu_groups") or ["核心业务"])[0])
        file_cnt = len(f.get("be_files", [])) + len(f.get("fe_files", [])) if is_fs else len(f.get("files", []))
        api_cnt = len(f.get("be_apis") or [c for c in f.get("call_chains", []) if c.get("kind") == "api"])
        page_cnt = len(f.get("fe_pages") or [])
        table_cnt = len(f.get("tables") or {})
        rows.append(
            {
                "key": k,
                "zh_name": zh_name,
                "menu_group": menu_group,
                "files": file_cnt,
                "apis": api_cnt,
                "pages": page_cnt,
                "tables": table_cnt,
                "status": status,
                "stale": k in stale_set,
            }
        )

    if getattr(args, "json", False):
        print(
            json.dumps(
                {"mode": data.get("mode", "single"), "count": len(rows), "features": rows},
                ensure_ascii=False,
                indent=2,
            )
        )
        return

    print(f"FEATURES ({len(rows)}, mode={data.get('mode', 'single')}):")
    for r in rows:
        stale_tag = " [STALE]" if r["stale"] else ""
        print(
            f"  {r['key']:<22} {r['status']:<7}{stale_tag}  "
            f"files={r['files']:<3} apis={r['apis']:<3} pages={r['pages']:<2} tables={r['tables']:<2}  "
            f"[{r['menu_group']}] {r['zh_name']}"
        )


def cmd_search(args: argparse.Namespace) -> None:
    repo = Path(args.repo).resolve()
    out_dir = resolve_out_dir(repo, args.out, args.outside)
    data = _load_codemap_json(out_dir)
    _, nars = load_narratives(out_dir)
    is_fs = data.get("mode") == "fullstack"
    features = data["unified_features"] if is_fs else data["features"]

    q = " ".join((args.query or "").strip().lower().split())
    limit = max(1, int(getattr(args, "limit", 20) or 20))
    hits: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    def add_hit(kind: str, feature: str, match: str, detail: str = "") -> None:
        key = (kind, feature, match)
        if key in seen or len(hits) >= limit:
            return
        seen.add(key)
        hits.append({"kind": kind, "feature": feature, "match": match, "detail": detail})

    if q:
        for fk, f in features.items():
            nar = nars.get(fk) or {}
            zh_name = str(nar.get("zh_name") or (f.get("name_hints") or [fk])[0])
            feat_blob = " ".join(
                [
                    fk,
                    zh_name,
                    " ".join(str(x) for x in (f.get("name_hints") or [])),
                    " ".join(str(x) for x in (f.get("menu_groups") or [])),
                    str(nar.get("one_liner") or ""),
                    str(nar.get("summary") or ""),
                ]
            ).lower()
            if q in feat_blob:
                add_hit("feature", fk, f"{fk} ({zh_name})", str(nar.get("one_liner") or "")[:90])

            for pg in f.get("fe_pages") or []:
                blob = f"{pg.get('path', '')} {pg.get('title', '')} {pg.get('file', '')}".lower()
                if q in blob:
                    add_hit("page", fk, f"{pg.get('path', '')} {pg.get('title', '')}".strip(), pg.get("file", ""))

            for tbl, ops in (f.get("tables") or {}).items():
                if q in tbl.lower():
                    add_hit("table", fk, tbl, "/".join(ops))

            apis = f.get("be_apis") or [c for c in f.get("call_chains", []) if c.get("kind") == "api"]
            for ep in apis:
                path = ep.get("full_path") or ep.get("path") or ""
                ep_str = f"{ep.get('method', '')} {path}".strip()
                blob = f"{ep_str} {ep.get('handler', '')} {ep.get('summary', '')} {ep.get('file', '')}".lower()
                if q in blob:
                    add_hit("api", fk, ep_str, f"{ep.get('file', '')}:{ep.get('line', 0)}")
                nodes: list[dict[str, Any]] = []
                _walk_tree_nodes(ep.get("tree"), nodes)
                for n in nodes:
                    nblob = f"{n.get('name', '')} {n.get('label', '')} {n.get('file', '')}".lower()
                    if q in nblob:
                        add_hit("symbol", fk, str(n.get("name") or n.get("label") or ""), f"{n.get('file', '')}:{n.get('line', 0)}")

            for lk in f.get("fullstack_links") or []:
                nodes = []
                _walk_tree_nodes(lk.get("be_tree"), nodes)
                for n in nodes:
                    nblob = f"{n.get('name', '')} {n.get('label', '')} {n.get('file', '')}".lower()
                    if q in nblob:
                        add_hit("symbol", fk, str(n.get("name") or n.get("label") or ""), f"{n.get('file', '')}:{n.get('line', 0)}")

            f_files = (list(f.get("be_files") or []) + list(f.get("fe_files") or [])) if is_fs else list(f.get("files") or [])
            for fp in f_files:
                if q in fp.lower():
                    add_hit("file", fk, fp, fk)

    if getattr(args, "json", False):
        print(json.dumps({"query": args.query, "count": len(hits), "limit": limit, "hits": hits}, ensure_ascii=False, indent=2))
        return

    if not hits:
        print(f"No matches for '{args.query}'.")
        return
    print(f"SEARCH '{args.query}' ({len(hits)} hit(s), limit={limit}):")
    for h in hits:
        suffix = f"  ({h['detail']})" if h["detail"] else ""
        print(f"  [{h['kind']:<7}] [{h['feature']}] {h['match']}{suffix}")


def cmd_stats(args: argparse.Namespace) -> None:
    from validator import inspect_narrative_files

    repo = Path(args.repo).resolve()
    out_dir = resolve_out_dir(repo, args.out, args.outside)
    data = _load_codemap_json(out_dir)
    ov, nars = load_narratives(out_dir)
    is_fs = data.get("mode") == "fullstack"
    features = data["unified_features"] if is_fs else data["features"]
    feat_keys = list(features.keys())
    stale = compute_stale_features(data, data)
    health = inspect_narrative_files(out_dir, feat_keys)
    narrated = sum(1 for k in feat_keys if k in nars)
    drafts = len(health["drafts"])
    missing = len(feat_keys) - narrated
    pct = round(narrated * 100 / len(feat_keys)) if feat_keys else 100

    layers: dict[str, int] = {}
    smells: list[dict[str, Any]] = []
    if is_fs:
        be = data["backend"]
        fe = data["frontend"]
        be_tot = be.get("totals") or be.get("stats") or {}
        fe_tot = fe.get("totals") or fe.get("stats") or {}
        code_files = int(be_tot.get("code_files", 0)) + int(fe_tot.get("code_files", 0))
        pruned_ghosts = int(be_tot.get("pruned_ghost_edges", 0)) + int(fe_tot.get("pruned_ghost_edges", 0))
        for side, r in (("BE", be), ("FE", fe)):
            for mname, m in (r.get("layers") or r.get("modules") or {}).items():
                layers[f"{side}:{mname}"] = int(m.get("file_count", 0))
        smells = list(be.get("smells") or []) + list(fe.get("smells") or [])
        matched_routes = int(data.get("matched_route_count", data.get("matched_routes_count", 0)))
        unmatched_fe = int(data.get("unmatched_fe_calls_count", 0))
        unmatched_be = int(data.get("unmatched_be_apis_count", 0))
    else:
        tot = data.get("totals") or data.get("stats") or {}
        code_files = int(tot.get("code_files", 0))
        pruned_ghosts = int(tot.get("pruned_ghost_edges", 0))
        for mname, m in (data.get("layers") or data.get("modules") or {}).items():
            layers[mname] = int(m.get("file_count", 0))
        smells = list(data.get("smells") or [])
        matched_routes = 0
        unmatched_fe = 0
        unmatched_be = 0

    tables_set: set[str] = set()
    apis_cnt = 0
    pages_cnt = 0
    for f in features.values():
        tables_set.update((f.get("tables") or {}).keys())
        apis_cnt += len(f.get("be_apis") or [c for c in f.get("call_chains", []) if c.get("kind") == "api"])
        pages_cnt += len(f.get("fe_pages") or [])

    smells_by_kind: dict[str, int] = {}
    for sm in smells:
        sk = str(sm.get("kind") or "other")
        smells_by_kind[sk] = smells_by_kind.get(sk, 0) + 1

    payload = {
        "mode": data.get("mode", "single"),
        "generated_at": data.get("generated_at"),
        "overview": bool(ov),
        "features": len(feat_keys),
        "narrated": narrated,
        "drafts": drafts,
        "missing": missing,
        "stale": len(stale),
        "narrative_pct": pct,
        "code_files": code_files,
        "apis": apis_cnt,
        "pages": pages_cnt,
        "tables": len(tables_set),
        "matched_routes": matched_routes,
        "unmatched_fe_calls": unmatched_fe,
        "unmatched_be_apis": unmatched_be,
        "pruned_ghosts": pruned_ghosts,
        "layers": layers,
        "smell_count": len(smells),
        "smells_by_kind": smells_by_kind,
    }
    if getattr(args, "json", False):
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    print(f"CODEMAP STATS  mode={payload['mode']}  generated={payload['generated_at']}")
    print(
        f"  Features: {payload['features']}  Narrated: {narrated}/{payload['features']} ({pct}%)  "
        f"Drafts: {drafts}  Missing: {missing}  Stale: {len(stale)}"
    )
    print(
        f"  Code Files: {code_files}  APIs: {apis_cnt}  Pages: {pages_cnt}  "
        f"DB Tables: {len(tables_set)}  Pruned Ghosts: {pruned_ghosts}"
    )
    if is_fs:
        print(
            f"  Full-Stack Linking: matched={matched_routes}  "
            f"unmatched_fe={unmatched_fe}  unmatched_be={unmatched_be}"
        )
    if layers:
        top_layers = sorted(layers.items(), key=lambda kv: -kv[1])[:8]
        print("  Top Layers:", ", ".join(f"{k}({v})" for k, v in top_layers))
    if smells_by_kind:
        print("  Smells:", ", ".join(f"{k}={v}" for k, v in sorted(smells_by_kind.items())))


def cmd_check(args: argparse.Namespace) -> None:
    from validator import inspect_narrative_files, validate_codemap

    repo = Path(args.repo).resolve()
    out_dir = resolve_out_dir(repo, args.out, args.outside)
    cm_path = out_dir / "codemap.json"
    if not cm_path.exists():
        payload = {
            "ok": False,
            "initialized": False,
            "out_dir": str(out_dir),
            "error": f"codemap.json not found under {out_dir}; run `analyze` first",
        }
        if getattr(args, "json", False):
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"CHECK FAILED  {payload['error']}")
        raise SystemExit(1)

    data = _load_codemap_json(out_dir)
    ov, nars = load_narratives(out_dir)
    feats = list((data["unified_features"] if data.get("mode") == "fullstack" else data["features"]).keys())
    stale = compute_stale_features(data, data)
    missing = [k for k in feats if k not in nars]
    health = inspect_narrative_files(out_dir, feats)
    report = validate_codemap(out_dir, data)

    strict_blockers: list[str] = []
    if args.strict:
        if not ov:
            strict_blockers.append("missing _overview.json")
        if missing:
            strict_blockers.append(f"{len(missing)} missing narrative(s)")
        if health["drafts"]:
            strict_blockers.append(f"{len(health['drafts'])} draft narrative(s)")
        if stale:
            strict_blockers.append(f"{len(stale)} stale feature(s)")
        if report["warning_count"] > 0:
            strict_blockers.append(f"{report['warning_count']} validation warning(s)")

    ok = report["error_count"] == 0 and (not strict_blockers)
    payload = {
        "ok": ok,
        "strict": bool(args.strict),
        "out_dir": str(out_dir),
        "mode": data.get("mode", "single"),
        "overview": bool(ov),
        "total_features": len(feats),
        "narrated_count": len(feats) - len(missing),
        "missing": missing,
        "stale": stale,
        "drafts": health["drafts"],
        "invalid": health["invalid"],
        "orphans": health["orphans"],
        "validation": report,
        "strict_blockers": strict_blockers,
    }
    if getattr(args, "json", False):
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        tag = "OK" if ok else "FAILED"
        print(
            f"CHECK {tag}  narratives={len(feats) - len(missing)}/{len(feats)} "
            f"errors={report['error_count']} warnings={report['warning_count']} "
            f"drafts={len(health['drafts'])} stale={len(stale)}"
        )
        for item in report["issues"]:
            lvl = "ERROR" if item["level"] == "error" else "WARN "
            print(f"  [{lvl}] {item['file']} ({item['field']}): {item['message']}")
        for blocker in strict_blockers:
            print(f"  [STRICT] {blocker}")
    if not ok:
        raise SystemExit(1)


def cmd_clean(args: argparse.Namespace) -> None:
    repo = Path(args.repo).resolve()
    out_dir = resolve_out_dir(repo, args.out, args.outside)

    if args.xfg and not args.graphs:
        target_names = ["xfg"]
    else:
        target_names = ["codemap.html", "MODULES.md", "MODULES.skeleton.md", "flows", "xfg"]
        if args.graphs:
            target_names.extend(["graphs", "codemap.json"])

    removed: list[str] = []
    skipped: list[str] = []
    out_resolved = out_dir.resolve()
    for name in target_names:
        if name == "narrative":
            continue
        p = (out_resolved / name).resolve()
        if p.parent != out_resolved:
            continue
        if not p.exists():
            skipped.append(name)
            continue
        if not args.dry_run:
            if p.is_dir():
                shutil.rmtree(p)
            else:
                p.unlink()
        removed.append(name)

    payload = {
        "out_dir": str(out_resolved),
        "dry_run": bool(args.dry_run),
        "preserved": ["narrative"],
        "removed": removed,
        "skipped": skipped,
    }
    if getattr(args, "json", False):
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    prefix = "CLEAN (dry-run)" if args.dry_run else "CLEAN"
    print(f"{prefix}  out={out_resolved}  preserved=narrative/")
    print(f"  removed ({len(removed)}): {', '.join(removed) or 'none'}")


def match_trace_features(features: dict[str, dict[str, Any]], query: str) -> list[tuple[str, dict[str, Any]]]:
    """Match features by key, hints, method+URL (path/full_path), pages, handlers, links, or DB tables."""
    q = " ".join((query or "").strip().lower().split())
    if not q:
        return []

    ranked: list[tuple[int, str, dict[str, Any]]] = []
    for k, f in features.items():
        if q == k.lower():
            ranked.append((0, k, f))
            continue

        tokens: list[str] = [k]
        tokens.extend(str(x) for x in (f.get("name_hints") or []))
        tokens.extend(str(x) for x in (f.get("menu_groups") or []))
        tokens.extend(str(t) for t in (f.get("tables") or {}).keys())

        for pg in f.get("fe_pages") or []:
            tokens.extend([pg.get("path", ""), pg.get("title", ""), pg.get("file", "")])

        for lk in f.get("fullstack_links") or []:
            m = lk.get("method", "")
            bp = lk.get("be_path", "")
            fu = lk.get("fe_url", "")
            tokens.extend([
                bp,
                fu,
                f"{m} {bp}".strip(),
                f"{m} {fu}".strip(),
                lk.get("be_handler", ""),
                lk.get("fe_handler", ""),
                lk.get("be_file", ""),
                lk.get("fe_file", ""),
            ])

        for ch in f.get("be_apis") or f.get("call_chains") or []:
            m = ch.get("method", "")
            p = ch.get("path", "")
            fp = ch.get("full_path", "")
            tokens.extend([
                p,
                fp,
                f"{m} {fp}".strip(),
                f"{m} {p}".strip(),
                ch.get("handler", ""),
                ch.get("summary", ""),
                ch.get("title", ""),
                ch.get("file", ""),
            ])

        hay = "\n".join(" ".join(str(t).lower().split()) for t in tokens if t)
        if q in hay:
            priority = 1 if (q in k.lower() or any(q in str(h).lower() for h in (f.get("name_hints") or []))) else 2
            ranked.append((priority, k, f))

    ranked.sort(key=lambda item: item[0])
    return [(k, f) for _, k, f in ranked]


def cmd_trace(args: argparse.Namespace) -> None:
    repo = Path(args.repo).resolve()
    out_dir = resolve_out_dir(repo, args.out, args.outside)
    data = _load_codemap_json(out_dir)

    features = data["unified_features"] if data.get("mode") == "fullstack" else data["features"]
    matched = match_trace_features(features, args.query)
    limit = max(1, int(getattr(args, "limit", 5) or 5))
    max_lines = max(1, int(getattr(args, "max_lines", 14) or 14))
    tables_only = bool(getattr(args, "tables_only", False))

    if getattr(args, "json", False):
        payload = {
            "query": args.query,
            "count": len(matched),
            "matches": [
                {
                    "key": k,
                    "name_hints": f.get("name_hints") or [],
                    "menu_groups": f.get("menu_groups") or [],
                    "tables": f.get("tables") or {},
                    "statuses": f.get("statuses") or [],
                    "external_services": f.get("external_services") or [],
                    "fe_pages": [] if tables_only else (f.get("fe_pages") or []),
                    "fullstack_links": [] if tables_only else (f.get("fullstack_links") or []),
                    "be_apis": [] if tables_only else (f.get("be_apis") or [c for c in f.get("call_chains", []) if c.get("kind") == "api"]),
                }
                for k, f in matched[:limit]
            ],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    if not matched:
        print(f"No feature or endpoint matched '{args.query}'. Available features: {', '.join(features.keys())}")
        return

    for k, f in matched[:limit]:
        print(f"=== FEATURE: {k} ({', '.join(f.get('name_hints', [])[:3])}) ===")
        if f.get("tables"):
            print("  DB Tables:", ", ".join(f"{t}[{'/'.join(ops)}]" for t, ops in f["tables"].items()))
        elif tables_only:
            print("  DB Tables: none")
        if tables_only:
            print()
            continue
        if f.get("statuses"):
            print("  Statuses:", ", ".join(f["statuses"][:12]))
        if f.get("external_services"):
            print("  Externals:", ", ".join(f["external_services"]))
        if f.get("fe_pages"):
            print("  Frontend Pages:")
            for pg in f["fe_pages"][:8]:
                print(f"    - {pg['path']} 「{pg['title']}」 -> {pg['file']}")
        links = f.get("fullstack_links") or []
        if links:
            print(f"  Full-Stack Matched Routes ({len(links)}):")
            for lk in links[:12]:
                print(f"    * {lk['method']} {lk['be_path']}  (FE {lk['fe_file']}:{lk['fe_line']} -> BE {lk['be_file']}:{lk['be_line']})")
                for ln in format_tree_lines(lk.get("be_tree"), max_lines=max_lines, hide_noise=not args.show_noise):
                    print(f"      {ln}")
        else:
            apis = f.get("be_apis") or [c for c in f.get("call_chains", []) if c.get("kind") == "api"]
            print(f"  Backend Endpoints ({len(apis)}):")
            for ep in apis[:12]:
                print(f"    * {ep['method']} {ep.get('full_path') or ep.get('path')}  ({ep['file']}:{ep['line']})")
                for ln in format_tree_lines(ep.get("tree"), max_lines=max_lines, hide_noise=not args.show_noise):
                    print(f"      {ln}")
        print()


def cmd_impact(args: argparse.Namespace) -> None:
    repo = Path(args.repo).resolve()
    out_dir = resolve_out_dir(repo, args.out, args.outside)
    data = _load_codemap_json(out_dir)

    graph_dirs: list[tuple[str, Path]] = []
    if data.get("mode") == "fullstack":
        graph_dirs.append(("backend", Path(data["backend"]["graph_dir"])))
        graph_dirs.append(("frontend", Path(data["frontend"]["graph_dir"])))
    else:
        graph_dirs.append(("repo", Path(data["graph_dir"])))

    total_seeds = 0
    results: list[dict[str, Any]] = []
    for label, gdir in graph_dirs:
        if not (gdir / "graph.json").exists():
            continue
        res = query_impact(gdir, args.symbol, data, depth=args.depth)
        if res["seed_count"] == 0:
            continue
        total_seeds += res["seed_count"]
        results.append({"scope": label, **res})

    if getattr(args, "json", False):
        print(
            json.dumps(
                {
                    "query": args.symbol,
                    "depth": args.depth,
                    "total_seeds": total_seeds,
                    "results": results,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return

    for res in results:
        label = res["scope"]
        print(f"=== IMPACT [{label}] query={res['query']} (matched {res['seed_count']} seeds) ===")
        for s in res["seeds"]:
            print(f"  Seed: {s['symbol']} ({s['file']}:{s['line']})")
        print("  Impacted Features:", ", ".join(res["impacted_features"]) or "none")
        if res.get("impacted_tables"):
            print(
                "  Impacted DB Tables:",
                ", ".join(f"{t}[{'/'.join(ops)}]" for t, ops in res["impacted_tables"].items()),
            )
        if res["impacted_apis"]:
            print("  Impacted Backend APIs:")
            for a in res["impacted_apis"][:15]:
                print(f"    - [{a['feature']}] {a['method']} {a['path']} ({a['file']}:{a['line']})")
        if res["impacted_pages"]:
            print("  Impacted Frontend Pages / Calls:")
            for p in res["impacted_pages"][:15]:
                print(f"    - [{p['feature']}] {p['path']} {p['title']} ({p['file']})")
        print("  Upstream Callers (depth <= %d):" % args.depth)
        for sy in res["impacted_symbols"][:25]:
            print(f"    - [d={sy['depth']} {sy['relation']}] {sy['symbol']} ({sy['file']}:{sy['line']})")
        print()

    if total_seeds == 0:
        print(f"No symbol or file matched '{args.symbol}'. Try a function/class name or 'file.py::symbol'.")


def cmd_status(args: argparse.Namespace) -> None:
    from validator import inspect_narrative_files

    repo = Path(args.repo).resolve()
    out_dir = resolve_out_dir(repo, args.out, args.outside)
    cm_path = out_dir / "codemap.json"
    if not cm_path.exists():
        if getattr(args, "json", False):
            print(json.dumps({"initialized": False, "out_dir": str(out_dir)}, ensure_ascii=False, indent=2))
        else:
            print(f"NOT_INITIALIZED: {out_dir}")
        return
    data = _load_codemap_json(out_dir)
    ov, nars = load_narratives(out_dir)
    feats = list((data["unified_features"] if data.get("mode") == "fullstack" else data["features"]).keys())
    stale = compute_stale_features(data, data)
    missing = [k for k in feats if k not in nars]
    health = inspect_narrative_files(out_dir, feats)
    if getattr(args, "json", False):
        payload = {
            "initialized": True,
            "out_dir": str(out_dir),
            "mode": data.get("mode", "single"),
            "generated_at": data.get("generated_at"),
            "overview": bool(ov),
            "total_features": len(feats),
            "narrated_count": len(feats) - len(missing),
            "missing": missing,
            "stale": stale,
            "invalid": health["invalid"],
            "orphans": health["orphans"],
            "drafts": health["drafts"],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    print(f"MODE: {data.get('mode', 'single')}  GENERATED: {data.get('generated_at')}")
    print(f"OVERVIEW: {'yes' if ov else 'missing'}  NARRATIVES: {len(feats) - len(missing)}/{len(feats)}")
    print(f"MISSING ({len(missing)}): {', '.join(missing) or 'none'}")
    print(f"STALE_SINCE_LAST_RUN ({len(stale)}): {', '.join(stale) or 'none'}")
    if health["drafts"]:
        print(f"DRAFT_NARRATIVES ({len(health['drafts'])}): {', '.join(health['drafts'])}")
    if health["invalid"]:
        print(f"INVALID_NARRATIVES ({len(health['invalid'])}): {', '.join(health['invalid'])}")
    if health["orphans"]:
        print(f"ORPHAN_NARRATIVES ({len(health['orphans'])}): {', '.join(health['orphans'])}")


def cmd_validate(args: argparse.Namespace) -> None:
    from validator import validate_codemap

    repo = Path(args.repo).resolve()
    out_dir = resolve_out_dir(repo, args.out, args.outside)
    data = _load_codemap_json(out_dir)
    report = validate_codemap(out_dir, data)
    if getattr(args, "json", False):
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        status = "OK" if report["ok"] else "FAILED"
        print(
            f"VALIDATE {status}  files={report['checked_files']} "
            f"errors={report['error_count']} warnings={report['warning_count']}"
        )
        for item in report["issues"]:
            tag = "ERROR" if item["level"] == "error" else "WARN "
            print(f"  [{tag}] {item['file']} ({item['field']}): {item['message']}")
    if report["error_count"] > 0 or (args.strict and report["warning_count"] > 0):
        raise SystemExit(1)


def cmd_scaffold(args: argparse.Namespace) -> None:
    from scaffold import generate_scaffolds

    repo = Path(args.repo).resolve()
    out_dir = resolve_out_dir(repo, args.out, args.outside)
    data = _load_codemap_json(out_dir)
    result = generate_scaffolds(out_dir, data, feature_filter=args.feature, force=args.force)
    if getattr(args, "json", False):
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    print(f"SCAFFOLD  created={len(result['created'])} skipped={len(result['skipped'])}")
    print(f"  dir: {result['narrative_dir']}")
    if result["created"]:
        print(f"  created: {', '.join(result['created'])}")
    if result["skipped"]:
        print(f"  skipped (existing): {', '.join(result['skipped'])}")


def cmd_doctor(args: argparse.Namespace) -> None:
    from doctor import format_doctor_report, run_doctor

    repo_arg = getattr(args, "repo", None)
    out_arg = getattr(args, "out", None)
    outside = bool(getattr(args, "outside", False))
    repo_path = Path(repo_arg).resolve() if repo_arg else None
    out_dir = resolve_out_dir(repo_path or Path(".").resolve(), out_arg, outside) if (repo_path or out_arg or outside) else None
    report = run_doctor(repo=repo_path, out_dir=out_dir)
    if getattr(args, "json", False):
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_doctor_report(report))
    if not report["ok"]:
        raise SystemExit(1)


def cmd_register_ide(args: argparse.Namespace) -> None:
    from open_jetbrains import register_windows_protocols

    rows = register_windows_protocols(uninstall=args.uninstall)
    for r in rows:
        print(r)


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"%(prog)s {_skill_version()}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_an = sub.add_parser("analyze", help="Scan repo(s), prune graph, extract call chains & render")
    p_an.add_argument("repo", nargs="?", default=".")
    p_an.add_argument("--out", help="Custom output dir")
    p_an.add_argument("--outside", action="store_true", help="Write to <parent>/.codemap/<repo> instead of <repo>/.codemap")
    p_an.add_argument("--single", action="store_true", help="Disable sibling full-stack auto-pairing")
    p_an.add_argument("--frontend", help="Explicit frontend repo path for full-stack pairing")
    p_an.add_argument("--backend", help="Explicit backend repo path for full-stack pairing")
    p_an.add_argument("--exclude", action="append", default=[])
    p_an.add_argument("--no-default-excludes", action="store_true")
    p_an.add_argument("--max-files", type=int, default=40)
    p_an.add_argument("--skip-graphify", action="store_true")
    p_an.add_argument("--force", action="store_true")
    p_an.set_defaults(func=cmd_analyze)

    p_rd = sub.add_parser("render", help="Compile MODULES.md, flows/*.md and codemap.html")
    p_rd.add_argument("repo", nargs="?", default=".")
    p_rd.add_argument("--out")
    p_rd.add_argument("--outside", action="store_true")
    p_rd.add_argument("--map", action="store_true", help="Also build the xfg three-pane map (requires Node)")
    p_rd.add_argument("--scenario", default="s5", choices=["s1", "s2", "s3", "s4", "s5"])
    p_rd.add_argument("--feature", help="Feature key to focus (default: largest narrated feature)")
    p_rd.add_argument("--baseline", help="Git baseline for s2/s4")
    p_rd.add_argument("--current", default="HEAD")
    p_rd.set_defaults(func=cmd_render)

    p_ls = sub.add_parser("list", help="List discovered features with counts, narrative status & staleness")
    p_ls.add_argument("repo", nargs="?", default=".")
    p_ls.add_argument("--out")
    p_ls.add_argument("--outside", action="store_true")
    p_ls.add_argument("--json", action="store_true", help="Emit feature list as JSON")
    p_ls.set_defaults(func=cmd_list)

    p_sr = sub.add_parser("search", help="Search across features, pages, APIs, call-tree symbols, files & tables")
    p_sr.add_argument("query")
    p_sr.add_argument("--repo", default=".")
    p_sr.add_argument("--out")
    p_sr.add_argument("--outside", action="store_true")
    p_sr.add_argument("--limit", type=int, default=20, help="Maximum hits to return (default: 20)")
    p_sr.add_argument("--json", action="store_true", help="Emit search results as JSON")
    p_sr.set_defaults(func=cmd_search)

    p_sa = sub.add_parser("stats", help="Summarize architecture metrics, layers, coverage & smells")
    p_sa.add_argument("repo", nargs="?", default=".")
    p_sa.add_argument("--out")
    p_sa.add_argument("--outside", action="store_true")
    p_sa.add_argument("--json", action="store_true", help="Emit metrics summary as JSON")
    p_sa.set_defaults(func=cmd_stats)

    p_ck = sub.add_parser("check", help="Run combined status + validate gate (ideal for CI)")
    p_ck.add_argument("repo", nargs="?", default=".")
    p_ck.add_argument("--out")
    p_ck.add_argument("--outside", action="store_true")
    p_ck.add_argument("--strict", action="store_true", help="Fail on warnings, missing narratives, drafts, or stale features")
    p_ck.add_argument("--json", action="store_true", help="Emit combined check report as JSON")
    p_ck.set_defaults(func=cmd_check)

    p_cl = sub.add_parser("clean", help="Remove regenerable outputs while preserving narrative/*.json")
    p_cl.add_argument("repo", nargs="?", default=".")
    p_cl.add_argument("--out")
    p_cl.add_argument("--outside", action="store_true")
    p_cl.add_argument("--graphs", action="store_true", help="Also remove cached graphs/ and codemap.json (narrative/ is still preserved)")
    p_cl.add_argument("--xfg", action="store_true", help="Only remove xfg/ three-pane map outputs")
    p_cl.add_argument("--dry-run", action="store_true", help="Preview files to remove without deleting anything")
    p_cl.add_argument("--json", action="store_true", help="Emit cleanup summary as JSON")
    p_cl.set_defaults(func=cmd_clean)

    p_map = sub.add_parser("map", help="Build an xfg three-pane HTML map from analyze/render artifacts")
    p_map.add_argument("repo", nargs="?", default=".")
    p_map.add_argument("--out")
    p_map.add_argument("--outside", action="store_true")
    p_map.add_argument("--scenario", default="s5", choices=["s1", "s2", "s3", "s4", "s5"])
    p_map.add_argument("--feature", help="Feature key or name fragment")
    p_map.add_argument("--baseline", help="Git baseline ref for s2/s4 (s2 required; s4 defaults to origin/main or main)")
    p_map.add_argument("--current", default="HEAD", help="Git ref to compare against --baseline")
    p_map.add_argument("--data", help="Hand-authored map JSON (skips auto generation)")
    p_map.add_argument("--slug")
    p_map.add_argument("--force", action="store_true", help="Overwrite an existing HTML map")
    p_map.add_argument("--json", action="store_true", help="Emit generated artifact paths as JSON")
    p_map.set_defaults(func=cmd_map)

    p_tr = sub.add_parser("trace", help="Show Entry-to-Sink call trees for a feature/endpoint/symbol")
    p_tr.add_argument("query")
    p_tr.add_argument("--repo", default=".")
    p_tr.add_argument("--out")
    p_tr.add_argument("--outside", action="store_true")
    p_tr.add_argument("--show-noise", action="store_true")
    p_tr.add_argument("--limit", type=int, default=5, help="Maximum matching features to display (default: 5)")
    p_tr.add_argument("--max-lines", type=int, default=14, help="Maximum call-tree lines per endpoint (default: 14)")
    p_tr.add_argument("--tables-only", action="store_true", help="Only display DB tables per matched feature")
    p_tr.add_argument("--json", action="store_true", help="Emit structured JSON instead of text")
    p_tr.set_defaults(func=cmd_trace)

    p_im = sub.add_parser("impact", help="Reverse blast-radius analysis for a symbol/file")
    p_im.add_argument("symbol")
    p_im.add_argument("--repo", default=".")
    p_im.add_argument("--out")
    p_im.add_argument("--outside", action="store_true")
    p_im.add_argument("--depth", type=int, default=4)
    p_im.add_argument("--json", action="store_true", help="Emit structured JSON instead of text")
    p_im.set_defaults(func=cmd_impact)

    p_st = sub.add_parser("status", help="Show codemap coverage & git staleness")
    p_st.add_argument("repo", nargs="?", default=".")
    p_st.add_argument("--out")
    p_st.add_argument("--outside", action="store_true")
    p_st.add_argument("--json", action="store_true", help="Emit structured JSON instead of text")
    p_st.set_defaults(func=cmd_status)

    p_val = sub.add_parser("validate", help="Validate narrative/*.json schema and verify cited file:line refs")
    p_val.add_argument("repo", nargs="?", default=".")
    p_val.add_argument("--out")
    p_val.add_argument("--outside", action="store_true")
    p_val.add_argument("--strict", action="store_true", help="Exit non-zero on warnings as well as errors")
    p_val.add_argument("--json", action="store_true", help="Emit validation report as JSON")
    p_val.set_defaults(func=cmd_validate)

    p_sc = sub.add_parser("scaffold", help="Generate source-grounded draft narrative/*.json scaffolds")
    p_sc.add_argument("repo", nargs="?", default=".")
    p_sc.add_argument("--out")
    p_sc.add_argument("--outside", action="store_true")
    p_sc.add_argument("--feature", help="Only scaffold a specific feature key")
    p_sc.add_argument("--force", action="store_true", help="Overwrite existing narrative JSON files")
    p_sc.add_argument("--json", action="store_true", help="Emit generation summary as JSON")
    p_sc.set_defaults(func=cmd_scaffold)

    p_doc = sub.add_parser("doctor", help="Diagnose local runtime tools, bundled skill assets, and optional repo")
    p_doc.add_argument("repo", nargs="?", default=None, help="Optional target repository path to inspect")
    p_doc.add_argument("--out", help="Optional custom .codemap directory")
    p_doc.add_argument("--outside", action="store_true")
    p_doc.add_argument("--json", action="store_true", help="Emit diagnostic report as JSON")
    p_doc.set_defaults(func=cmd_doctor)

    p_reg = sub.add_parser("register-ide", help="Register HKCU pycharm://, webstorm://, idea:// URI handlers on Windows")
    p_reg.add_argument("--uninstall", action="store_true", help="Remove registered URI handlers")
    p_reg.set_defaults(func=cmd_register_ide)

    args = ap.parse_args()
    try:
        args.func(args)
    except KeyboardInterrupt:
        raise SystemExit(130) from None


if __name__ == "__main__":
    main()
