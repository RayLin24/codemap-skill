"""codemap CLI — Global Code Map, Full-Stack Call Chain & Beginner Business Guide Engine.

Subcommands:
  analyze [repo]   Extract AST, prune ghost edges, detect full-stack pair, build call
                   trees & DB table map, write .codemap/ (auto-adds .git/info/exclude).
  render  [repo]   Compile MODULES.md, flows/*.md, and interactive codemap.html from
                   codemap.json + narrative/*.json.
  trace   <query>  Print Entry-to-Sink call trees & DB sinks matching a feature/URL/symbol.
  impact  <symbol> Reverse blast-radius lookup up to APIs & frontend pages.
  status  [repo]   Check graph freshness, narrative progress, and changed/stale features.
  validate [repo]  Validate narrative/*.json schema, Mermaid headers, and cited file:line refs.
  scaffold [repo]  Generate source-grounded draft narrative/*.json scaffolds from codemap.json.
  doctor           Check Python, uvx, git, Node, Chrome, and bundled asset readiness.
  map     [repo]   Build an xfg three-pane HTML map from codemap.json + narrative.
"""

from __future__ import annotations

import argparse
import json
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


def resolve_out_dir(repo: Path, explicit_out: str | None, outside: bool) -> Path:
    if explicit_out:
        return Path(explicit_out).resolve()
    if outside:
        return (repo.parent / ".codemap" / repo.name).resolve()
    return (repo / ".codemap").resolve()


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
    cm_path = out_dir / "codemap.json"
    if not cm_path.exists():
        raise SystemExit(f"codemap.json not found under {out_dir}; run `analyze` first")
    codemap_data = json.loads(cm_path.read_text(encoding="utf-8"))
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
) -> None:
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
    print(f"XFG_MAP scenario={result['scenario']} slug={result['slug']}")
    print(f"  json: {result['json']}")
    if result.get("html"):
        print(f"  html: {result['html']}")
    print(f"  dir:  {result['dir']}")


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
    )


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
    cm_path = out_dir / "codemap.json"
    if not cm_path.exists():
        raise SystemExit(f"codemap.json not found under {out_dir}; run `analyze` first")
    data = json.loads(cm_path.read_text(encoding="utf-8"))

    features = data["unified_features"] if data.get("mode") == "fullstack" else data["features"]
    matched = match_trace_features(features, args.query)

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
                    "fe_pages": f.get("fe_pages") or [],
                    "fullstack_links": f.get("fullstack_links") or [],
                    "be_apis": f.get("be_apis") or [c for c in f.get("call_chains", []) if c.get("kind") == "api"],
                }
                for k, f in matched[:5]
            ],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    if not matched:
        print(f"No feature or endpoint matched '{args.query}'. Available features: {', '.join(features.keys())}")
        return

    for k, f in matched[:5]:
        print(f"=== FEATURE: {k} ({', '.join(f.get('name_hints', [])[:3])}) ===")
        if f.get("tables"):
            print("  DB Tables:", ", ".join(f"{t}[{'/'.join(ops)}]" for t, ops in f["tables"].items()))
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
                for ln in format_tree_lines(lk.get("be_tree"), max_lines=14, hide_noise=not args.show_noise):
                    print(f"      {ln}")
        else:
            apis = f.get("be_apis") or [c for c in f.get("call_chains", []) if c.get("kind") == "api"]
            print(f"  Backend Endpoints ({len(apis)}):")
            for ep in apis[:12]:
                print(f"    * {ep['method']} {ep.get('full_path') or ep.get('path')}  ({ep['file']}:{ep['line']})")
                for ln in format_tree_lines(ep.get("tree"), max_lines=14, hide_noise=not args.show_noise):
                    print(f"      {ln}")
        print()


def cmd_impact(args: argparse.Namespace) -> None:
    repo = Path(args.repo).resolve()
    out_dir = resolve_out_dir(repo, args.out, args.outside)
    cm_path = out_dir / "codemap.json"
    if not cm_path.exists():
        raise SystemExit(f"codemap.json not found under {out_dir}; run `analyze` first")
    data = json.loads(cm_path.read_text(encoding="utf-8"))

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
    data = json.loads(cm_path.read_text(encoding="utf-8"))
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
    cm_path = out_dir / "codemap.json"
    if not cm_path.exists():
        raise SystemExit(f"codemap.json not found under {out_dir}; run `analyze` first")
    data = json.loads(cm_path.read_text(encoding="utf-8"))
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
    cm_path = out_dir / "codemap.json"
    if not cm_path.exists():
        raise SystemExit(f"codemap.json not found under {out_dir}; run `analyze` first")
    data = json.loads(cm_path.read_text(encoding="utf-8"))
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

    report = run_doctor()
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
    p_map.set_defaults(func=cmd_map)

    p_tr = sub.add_parser("trace", help="Show Entry-to-Sink call trees for a feature/endpoint/symbol")
    p_tr.add_argument("query")
    p_tr.add_argument("--repo", default=".")
    p_tr.add_argument("--out")
    p_tr.add_argument("--outside", action="store_true")
    p_tr.add_argument("--show-noise", action="store_true")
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

    p_doc = sub.add_parser("doctor", help="Diagnose local runtime tools and bundled skill assets")
    p_doc.add_argument("--json", action="store_true", help="Emit diagnostic report as JSON")
    p_doc.set_defaults(func=cmd_doctor)

    p_reg = sub.add_parser("register-ide", help="Register HKCU pycharm://, webstorm://, idea:// URI handlers on Windows")
    p_reg.add_argument("--uninstall", action="store_true", help="Remove registered URI handlers")
    p_reg.set_defaults(func=cmd_register_ide)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
