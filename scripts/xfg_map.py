"""Build an xfg three-pane code map from codemap analyze/render artifacts.

The HTML engine, mermaid bundle, validator, and CDP render check are vendored
from fuzhengwei/xfg-coding-map-skills (MIT, author xiaofuge). Security patches
in the validator, slug join, and mermaid securityLevel are recorded in
vendor/xfg-coding-map/ATTRIBUTION.md.

Generation fills the JSON contract (meta, over, seq, flow, tree, docs, tour)
and `scripts/build-map.mjs` replaces the template MAP-DATA region. This module
is the adapter.

S2/S4 diff collection follows scripts/extract-diff.sh (name-status, numstat,
shortstat, directory counts) in Python so the CLI works without bash.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path
from typing import Any

from render import load_narratives

VENDOR_ROOT = Path(__file__).resolve().parent.parent / "vendor" / "xfg-coding-map"
BUILD_MAP = VENDOR_ROOT / "scripts" / "build-map.mjs"

SCENARIOS = ("s1", "s2", "s3", "s4", "s5")

CLASSDEFS = """\
    classDef newc fill:#e6f6ec,stroke:#17a45f,stroke-width:2px,color:#0b5c3a
    classDef oldc fill:#f1f3f6,stroke:#9aa3af,stroke-width:1.2px,stroke-dasharray:5 3,color:#5a6068
    classDef extc fill:#eaf1fe,stroke:#3574f0,stroke-width:1.6px,color:#1c3257
    classDef warnc fill:#fff4e0,stroke:#e6a23c,stroke-width:1.6px,color:#7a4101
    classDef errc fill:#fdecec,stroke:#e5484d,stroke-width:1.8px,color:#b3232a"""

ROLE_ORDER = (
    "frontend",
    "router",
    "fe_api",
    "api",
    "service",
    "domain",
    "db",
    "table",
    "external",
    "core",
)
ROLE_PKG = {
    "frontend": "前端页面",
    "router": "前端路由",
    "fe_api": "前端请求",
    "api": "后端接口",
    "service": "业务规则",
    "domain": "领域模型",
    "db": "数据访问",
    "table": "数据表",
    "external": "外部依赖",
    "core": "其他代码",
}
MAX_METHODS = 8


def esc(text: Any) -> str:
    s = "" if text is None else str(text)
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def mermaid_text(text: Any) -> str:
    s = "" if text is None else str(text)
    s = s.replace("\r", " ").replace("\n", " ")
    s = s.replace("`", "'").replace("${", "").replace("</", "")
    s = s.replace('"', "'").replace("|", "/").replace("{", "(").replace("}", ")")
    s = s.replace("[", "(").replace("]", ")")
    s = re.sub(r"<(?!br/>)", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9_-]+", "-", (text or "map").lower()).strip("-")
    return s or "map"


# Filesystem slug for `.codemap/xfg/<slug>/`. Dots are rejected so `..` and
# absolute paths cannot escape that directory. Matches build-map.mjs.
_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
_COMMIT_RE = re.compile(r"^[0-9a-fA-F]{40}$")


def require_slug(value: str, source: str) -> str:
    """Reject a slug that could be a path. Does not rewrite it."""
    slug = value.strip() if isinstance(value, str) else ""
    if not _SLUG_RE.fullmatch(slug):
        raise SystemExit(
            f"refusing unsafe slug from {source}: {value!r}. "
            "Use letters, digits, hyphens, and underscores, starting with a letter or digit."
        )
    return slug


def map_slug(explicit: str | None, focus_key: str, scenario: str) -> str:
    if explicit is not None:
        return require_slug(explicit, "--slug")
    raw = slugify(focus_key).lstrip("_-")
    candidate = f"{raw}-{scenario}" if raw else f"map-{scenario}"
    if not _SLUG_RE.fullmatch(candidate):
        candidate = f"map-{scenario}"
    return candidate


def allocate_map_dir(out_dir: Path, slug_value: str) -> Path:
    """Directory under ``out_dir/xfg`` for this slug. Never a parent or sibling."""
    slug_value = require_slug(slug_value, "slug")
    root = (out_dir / "xfg").resolve()
    map_dir = (root / slug_value).resolve()
    if map_dir == root or not map_dir.is_relative_to(root):
        raise SystemExit(f"refusing to write map outside {root}")
    return map_dir


def node_id(token: str, used: set[str]) -> str:
    base = re.sub(r"[^A-Za-z0-9_]", "_", token) or "N"
    if base[0].isdigit():
        base = "N_" + base
    if base.lower() == "end":
        base = "EndNode"
    base = base[:48]
    cand = base
    n = 2
    while cand in used:
        cand = f"{base[:40]}_{n}"
        n += 1
    used.add(cand)
    return cand


_SOURCE_EXT_RE = re.compile(
    r"\.(py|java|kt|vue|svelte|ts|tsx|js|jsx|mjs|go|rs|rb|php|cs|graphql|gql)$",
    re.IGNORECASE,
)


def map_role(path: str) -> str:
    low = path.replace("\\", "/").lower()
    padded = "/" + low.lstrip("/")
    name = low.rsplit("/", 1)[-1]
    if name.endswith((".graphql", ".gql")):
        return "api"
    if "/app/api/" in padded or "/pages/api/" in padded:
        return "api"
    if re.search(r"\.controller\.[a-z]+$", name):
        return "api"
    if re.search(r"\.service\.[a-z]+$", name):
        return "service"
    if re.search(r"\.(?:repository|repo|dao)\.[a-z]+$", name):
        return "db"
    if re.search(r"\.(?:entity|model|schema)\.[a-z]+$", name):
        return "domain"
    if name.endswith((".vue", ".svelte", ".tsx", ".jsx")) or "/views/" in padded or "/pages/" in padded:
        return "frontend"
    if "/router/" in padded or "/routers/" in padded and name.endswith((".ts", ".js", ".tsx", ".jsx")):
        return "router"
    if name.endswith((".ts", ".js", ".mjs")) and "/api/" in padded:
        return "fe_api"
    if (
        name.endswith(("dbcontext.cs", "schema.prisma"))
        or any(
            k in padded
            for k in (
                "/repositories/",
                "/repository/",
                "/dao/",
                "/mapper/",
                "/internal/repo/",
                "/internal/store/",
                "/dbcontext/",
            )
        )
        or (name.endswith(".cs") and "/data/" in padded)
    ):
        return "db"
    if any(k in padded for k in ("/services/", "/service/", "/jobs/", "/workers/", "/tasks/", "/consumers/")):
        return "service"
    if any(
        k in padded
        for k in ("/domain/", "/entities/", "/entity/", "/models/", "/model/", "/app/models/")
    ) or name == "schema.rs":
        return "domain"
    if any(
        k in padded
        for k in (
            "/routes/",
            "/controllers/",
            "/controller/",
            "/app/controllers/",
            "/app/http/controllers/",
            "/endpoints/",
            "/handlers/",
            "/internal/handler/",
            "/cmd/",
            "/graphql/",
            "/resolvers/",
        )
    ):
        return "api"
    if name.endswith((".py", ".java", ".kt", ".go", ".rs", ".rb", ".php", ".cs")) and "/api/" in padded:
        return "api"
    return "core"


def norm_symbol(label: str) -> str:
    s = (label or "").strip()
    if s.endswith("()"):
        s = s[:-2]
    if s.startswith("."):
        s = s[1:]
    return s.strip()


def is_noise_symbol(name: str) -> bool:
    n = norm_symbol(name)
    if not n or n in {"get", "post", "put", "delete", "name", "version", "private", "ref_http"}:
        return True
    if n.startswith("__") or n in {"__init__", "get_db", "get_current_user"}:
        return True
    return False


def git_run(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    # core.quotepath=false keeps CJK paths as UTF-8. Default git prints
    # "\346\226\207..." which never matches feature file keys.
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "core.quotepath=false", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _commit_sha(repo: Path, ref: str) -> str | None:
    """Resolve ``ref`` to a full SHA.

    An argument git would treat as an option (``--output=/tmp/file``) raises
    instead of being forwarded. A name that is simply not a commit returns None.
    """
    ref = (ref or "").strip()
    if not ref or ref.startswith("-") or any(ch in ref for ch in "\r\n\x00"):
        raise SystemExit(f"refusing unsafe git ref: {ref!r}")
    proc = git_run(repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
    sha = (proc.stdout or "").strip()
    if proc.returncode != 0 or not _COMMIT_RE.fullmatch(sha):
        return None
    return sha


def is_git_repo(path: Path) -> bool:
    if not path.is_dir():
        return False
    return git_run(path, "rev-parse", "--is-inside-work-tree").stdout.strip() == "true"


def load_graph(path: Path | None) -> dict[str, Any] | None:
    if path is None:
        return None
    gpath = path / "graph.json"
    if not gpath.is_file():
        return None
    try:
        return json.loads(gpath.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def graph_dirs(codemap: dict[str, Any]) -> list[Path]:
    if codemap.get("mode") == "fullstack":
        dirs = []
        for side in ("frontend", "backend"):
            raw = (codemap.get(side) or {}).get("graph_dir")
            if raw:
                dirs.append(Path(raw))
        return dirs
    raw = codemap.get("graph_dir")
    return [Path(raw)] if raw else []


def feature_map(codemap: dict[str, Any]) -> dict[str, dict[str, Any]]:
    if codemap.get("mode") == "fullstack":
        return codemap.get("unified_features") or {}
    return codemap.get("features") or {}


def side_feature(codemap: dict[str, Any], feat: dict[str, Any], side: str) -> dict[str, Any] | None:
    if codemap.get("mode") != "fullstack":
        return feat if side == "backend" else None
    key = feat.get("be_key") if side == "backend" else feat.get("fe_key")
    if not key:
        return None
    return (codemap.get(side) or {}).get("features", {}).get(key)


def feature_files(feat: dict[str, Any]) -> list[str]:
    files: list[str] = []
    for key in ("fe_files", "be_files", "files"):
        for f in feat.get(key) or []:
            if f and f not in files:
                files.append(f)
    return files


def iter_trees(feat: dict[str, Any]) -> list[dict[str, Any]]:
    trees: list[dict[str, Any]] = []
    for ep in feat.get("be_apis") or []:
        if ep.get("tree"):
            trees.append(ep["tree"])
    for jb in feat.get("be_jobs") or []:
        if jb.get("tree"):
            trees.append(jb["tree"])
    for gq in feat.get("be_graphql") or []:
        if gq.get("tree"):
            trees.append(gq["tree"])
    for pg in feat.get("fe_pages") or []:
        for t in pg.get("trees") or []:
            if t:
                trees.append(t)
    for lk in feat.get("fullstack_links") or []:
        if lk.get("be_tree"):
            trees.append(lk["be_tree"])
    for ch in feat.get("call_chains") or []:
        if ch.get("tree"):
            trees.append(ch["tree"])
        for t in ch.get("trees") or []:
            if t:
                trees.append(t)
    return trees


def _add_external(externals: list[str], name: str) -> None:
    name = (name or "").strip()
    if not name:
        return
    for i, existing in enumerate(externals):
        if name == existing or name in existing or existing in name:
            if len(name) > len(existing):
                externals[i] = name
            return
    externals.append(name)


def file_call_edges(tree: dict[str, Any] | None) -> set[tuple[str, str]]:
    """Parent/child file edges. Flattened sibling order is not a call."""
    edges: set[tuple[str, str]] = set()

    def walk(node: dict[str, Any] | None, parent_file: str) -> None:
        if not node or node.get("folded"):
            return
        sf = (node.get("file") or "").replace("\\", "/")
        if parent_file and sf and parent_file != sf:
            edges.add((parent_file, sf))
        for ch in node.get("children") or []:
            walk(ch, sf or parent_file)

    walk(tree, "")
    return edges


def walk_visible(tree: dict[str, Any] | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def walk(node: dict[str, Any] | None) -> None:
        if not node or node.get("folded"):
            return
        out.append(node)
        for ch in node.get("children") or []:
            walk(ch)

    walk(tree)
    return out


def _iter_flow_steps(nodes: list[Any] | None) -> list[dict[str, Any]]:
    """Flatten top-level flow nodes and any nested loop.steps without mutating input."""
    out: list[dict[str, Any]] = []
    for item in nodes or []:
        if not isinstance(item, dict):
            continue
        out.append(item)
        if item.get("kind") == "loop":
            out.extend(_iter_flow_steps(item.get("steps")))
    return out


def code_refs(narrative: dict[str, Any]) -> list[dict[str, Any]]:
    refs: list[dict[str, Any]] = []

    def take(item: Any) -> None:
        if isinstance(item, dict) and (item.get("symbol") or item.get("file")):
            refs.append(item)
        elif isinstance(item, list):
            for x in item:
                take(x)

    for step in _iter_flow_steps(narrative.get("flow")):
        take(step.get("code"))
    for bucket in ("rules", "pitfalls", "key_steps"):
        for item in narrative.get(bucket) or []:
            if isinstance(item, dict):
                take(item.get("code"))
                if item.get("symbol") and item.get("file"):
                    refs.append(item)
    return refs


def file_matches(ref_file: str, path: str) -> bool:
    a = ref_file.replace("\\", "/").lstrip("./")
    b = path.replace("\\", "/")
    return bool(a) and (a == b or b.endswith("/" + a) or a.endswith("/" + b))


def blurb_for(symbol: str, file: str, narrative: dict[str, Any]) -> str:
    want = norm_symbol(symbol)
    for step in _iter_flow_steps(narrative.get("flow")):
        codes = step.get("code") or []
        if isinstance(codes, dict):
            codes = [codes]
        for c in codes:
            if not isinstance(c, dict):
                continue
            if norm_symbol(c.get("symbol") or "") == want and file_matches(c.get("file") or file, file):
                return str(c.get("note") or step.get("title") or "")
    for item in (narrative.get("key_steps") or []) + (narrative.get("rules") or []) + (narrative.get("pitfalls") or []):
        if not isinstance(item, dict):
            continue
        if norm_symbol(item.get("symbol") or "") == want and file_matches(item.get("file") or "", file):
            return str(item.get("plain_desc") or item.get("title") or "")
    return ""


def class_name_for(path: str, symbols: list[str]) -> str:
    base = Path(path).name
    stem = Path(path).stem
    for raw in symbols:
        name = norm_symbol(raw)
        if not name or name in {base, stem} or is_noise_symbol(name):
            continue
        if name[:1].isupper() and not raw.strip().startswith("."):
            return name
    return base


def enrich_files_from_graphs(seed: set[str], graphs: list[dict[str, Any]]) -> dict[str, Any]:
    """One/two hop callers of feature files, plus contained method labels.

    Unified features often list only the API module. The page that calls it is
    still in graph.json.
    """
    methods: dict[str, list[str]] = defaultdict(list)
    known = set(seed)
    frontier = set(seed)
    for _hop in range(2):
        nxt: set[str] = set()
        for graph in graphs:
            nodes = {n.get("id"): n for n in graph.get("nodes") or [] if n.get("id")}
            id_file = {i: (n.get("source_file") or "").replace("\\", "/") for i, n in nodes.items()}
            for e in graph.get("links") or []:
                rel = e.get("relation") or ""
                src, tgt = e.get("source"), e.get("target")
                sf, tf = id_file.get(src, ""), id_file.get(tgt, "")
                if rel == "contains" and sf and sf in known:
                    parent_file = sf
                    child = nodes.get(tgt) or {}
                    child_sf = child.get("source_file")
                    if isinstance(child_sf, str) and child_sf.replace("\\", "/") != parent_file:
                        continue
                    label = child.get("label") or ""
                    if label and not is_noise_symbol(label):
                        if label not in methods[parent_file]:
                            methods[parent_file].append(label)
                if tf in frontier and sf and sf not in known:
                    name = Path(sf).name
                    if name in {"package.json", "pyproject.toml", "main.py"} or name.startswith("__init__"):
                        continue
                    if not _SOURCE_EXT_RE.search(sf):
                        continue
                    if rel == "calls":
                        nxt.add(sf)
                    elif rel in {"dynamic_import", "imports_from", "imports"} and (
                        "/router/" in sf or name.endswith((".vue", ".svelte", ".tsx", ".jsx"))
                    ):
                        nxt.add(sf)
        known |= nxt
        frontier = nxt
    return {"files": sorted(known), "methods": methods}


def collect_model(codemap: dict[str, Any], narratives: dict[str, dict[str, Any]], feature_key: str | None, scenario: str) -> dict[str, Any]:
    feats = feature_map(codemap)
    if not feats:
        raise SystemExit("codemap.json has no features; run analyze first")

    def score(key: str, feat: dict[str, Any]) -> tuple[int, int, int]:
        nar = 1 if key in narratives else 0
        files = len(feature_files(feat))
        links = len(feat.get("fullstack_links") or [])
        return (nar, links, files)

    ordered = sorted(feats.items(), key=lambda kv: score(kv[0], kv[1]), reverse=True)
    if feature_key:
        q = feature_key.lower()
        picked = [(k, f) for k, f in feats.items() if q == k.lower() or q in k.lower() or q in json.dumps(f.get("name_hints") or [], ensure_ascii=False).lower()]
        if not picked:
            raise SystemExit(f"no feature matched {feature_key!r}. Available: {', '.join(feats)}")
        ordered = picked + [kv for kv in ordered if kv[0] not in {k for k, _ in picked}]

    focus_keys = [ordered[0][0]] if scenario in {"s1", "s3"} else [k for k, _ in ordered]
    # S5/S2/S4 can span features; cap later by class count.
    graphs = [g for g in (load_graph(p) for p in graph_dirs(codemap)) if g]
    classes: list[dict[str, Any]] = []
    seen_files: set[str] = set()
    edges: set[tuple[str, str]] = set()
    tables: dict[str, list[str]] = {}
    externals: list[str] = []
    file_apis: dict[str, list[str]] = defaultdict(list)
    file_pages: dict[str, list[str]] = defaultdict(list)
    file_jobs: dict[str, list[str]] = defaultdict(list)
    file_graphql: dict[str, list[str]] = defaultdict(list)
    primary_tree: list[dict[str, Any]] = []
    primary_raw: dict[str, Any] | None = None
    primary_link: dict[str, Any] | None = None

    for key in focus_keys:
        feat = feats[key]
        nar = narratives.get(key) or {}
        for t, ops in (feat.get("tables") or {}).items():
            tables.setdefault(t, [])
            for op in ops:
                if op not in tables[t]:
                    tables[t].append(op)
        for ex in list(feat.get("external_services") or []) + [d for d in (nar.get("external_deps") or []) if isinstance(d, str)]:
            _add_external(externals, ex)

        for ep in list(feat.get("be_apis") or []) + [c for c in (feat.get("call_chains") or []) if c.get("kind") == "api"]:
            ef = (ep.get("file") or "").replace("\\", "/")
            ep_path = ep.get("full_path") or ep.get("path") or ""
            ep_label = f"{ep.get('method') or 'API'} {ep_path}".strip()
            if ef and ep_path and ep_label not in file_apis[ef]:
                file_apis[ef].append(ep_label)
        for pg in list(feat.get("fe_pages") or []) + [c for c in (feat.get("call_chains") or []) if c.get("kind") == "page"]:
            pf = (pg.get("file") or "").replace("\\", "/")
            pp = pg.get("path") or ""
            pt = pg.get("title") or ""
            pg_label = f"{pp} ({pt})".strip() if pt else pp
            if pf and pp and pg_label not in file_pages[pf]:
                file_pages[pf].append(pg_label)
        for jb in list(feat.get("be_jobs") or []) + [c for c in (feat.get("call_chains") or []) if c.get("kind") == "job"]:
            jf = (jb.get("file") or "").replace("\\", "/")
            jp = jb.get("full_path") or jb.get("path") or jb.get("handler") or ""
            j_label = f"{jb.get('method') or 'JOB'} {jp}".strip()
            if jf and jp and j_label not in file_jobs[jf]:
                file_jobs[jf].append(j_label)
        for gq in list(feat.get("be_graphql") or []) + [c for c in (feat.get("call_chains") or []) if c.get("kind") == "graphql"]:
            gf = (gq.get("file") or "").replace("\\", "/")
            gp = gq.get("full_path") or gq.get("path") or gq.get("handler") or ""
            g_label = f"{gq.get('method') or 'GQL'} {gp}".strip()
            if gf and gp and g_label not in file_graphql[gf]:
                file_graphql[gf].append(g_label)

        seeds = set(feature_files(feat))
        enriched: dict[str, Any] = enrich_files_from_graphs(seeds, graphs) if graphs else {"files": sorted(seeds), "methods": {}}
        symbol_pool: dict[str, list[str]] = defaultdict(list)
        for side in ("backend", "frontend"):
            side_feat = side_feature(codemap, feat, side)
            if not side_feat:
                continue
            for sym in side_feat.get("top_symbols") or []:
                sf = (sym.get("file") or "").replace("\\", "/")
                if sf and sym.get("name"):
                    symbol_pool[sf].append(sym["name"])
        for f, labels in enriched["methods"].items():
            symbol_pool[f].extend(labels)

        tree_methods: dict[str, list[tuple[str, int]]] = defaultdict(list)
        best: list[dict[str, Any]] = []
        best_raw: dict[str, Any] | None = None
        for tree in iter_trees(feat):
            nodes = walk_visible(tree)
            if len(nodes) > len(best):
                best = nodes
                best_raw = tree
            edges |= file_call_edges(tree)
            for n in nodes:
                sf = (n.get("file") or "").replace("\\", "/")
                sym = norm_symbol(n.get("symbol") or "")
                if not sf or not sym or is_noise_symbol(sym):
                    continue
                symbol_pool[sf].append(sym)
                line = int(n.get("line") or 0)
                if (sym, line) not in tree_methods[sf]:
                    tree_methods[sf].append((sym, line))
                for tbl in n.get("tables") or {}:
                    tables.setdefault(tbl, [])
        if len(best) > len(primary_tree):
            primary_tree = best
            primary_raw = best_raw
            links = feat.get("fullstack_links") or []
            primary_link = None
            for lk in links:
                if lk.get("be_tree") is best_raw or walk_visible(lk.get("be_tree")) == best:
                    primary_link = lk
                    break

        for lk in feat.get("fullstack_links") or []:
            ff = (lk.get("fe_file") or "").replace("\\", "/")
            bf = (lk.get("be_file") or "").replace("\\", "/")
            if ff and bf:
                edges.add((ff, bf))
            if ff and lk.get("fe_handler"):
                symbol_pool[ff].append(lk["fe_handler"])
                tree_methods[ff].append((norm_symbol(lk["fe_handler"]), int(lk.get("fe_line") or 0)))

        for ref in code_refs(nar):
            rf = (ref.get("file") or "").replace("\\", "/")
            if not rf:
                continue
            # Attach narrative files that already belong to this feature or were enriched.
            match = next((f for f in enriched["files"] if file_matches(rf, f)), "")
            if match and ref.get("symbol"):
                symbol_pool[match].append(ref["symbol"])

        for path in enriched["files"]:
            if path in seen_files:
                continue
            if Path(path).name.startswith("__init__."):
                continue
            seen_files.add(path)
            methods = []
            used_names: set[str] = set()
            ordered_ms: list[tuple[str, int]] = []
            for sym, line in tree_methods.get(path, []):
                if sym not in used_names and not is_noise_symbol(sym):
                    used_names.add(sym)
                    ordered_ms.append((sym, line))
            for raw in symbol_pool.get(path, []):
                sym = norm_symbol(raw)
                if sym in used_names or is_noise_symbol(sym) or sym == Path(path).name:
                    continue
                if raw.strip().startswith(".") or raw.strip().endswith("()") or sym[:1].islower():
                    used_names.add(sym)
                    ordered_ms.append((sym, 0))
            cname = class_name_for(path, symbol_pool.get(path, []))
            # Real type names stay short and specific. File modules use the
            # filename so a kw like "leave" cannot match leaveApi or the table.
            if cname != Path(path).name and cname[:1].isupper():
                ctoken = cname
            else:
                ctoken = Path(path).name
            if any(c["token"] == ctoken for c in classes):
                ctoken = slugify(path).replace("-", "_")
            for sym, line in ordered_ms[:MAX_METHODS]:
                mtoken = f"{ctoken}.{sym}"
                methods.append(
                    {
                        "token": mtoken,
                        "name": sym,
                        "line": line,
                        "blurb": blurb_for(sym, path, nar),
                    }
                )
            classes.append(
                {
                    "token": ctoken,
                    "name": cname,
                    "file": path,
                    "role": map_role(path),
                    "feature": key,
                    "methods": methods,
                    "omitted": max(0, len(ordered_ms) - MAX_METHODS),
                }
            )

    if not classes:
        raise SystemExit("no code files to map; analyze output did not list feature files")

    # Tables and externals are diagram nodes, not source files.
    for name in sorted(tables):
        classes.append(
            {
                "token": f"table.{name}",
                "name": name,
                "file": name,
                "role": "table",
                "feature": focus_keys[0],
                "methods": [],
                "omitted": 0,
            }
        )
    for name in externals[:4]:
        classes.append(
            {
                "token": f"ext.{name}",
                "name": name,
                "file": name,
                "role": "external",
                "feature": focus_keys[0],
                "methods": [],
                "omitted": 0,
            }
        )

    # Cap source classes (prioritizing primary chain, connected files, and key layers) while keeping table/external.
    source = [c for c in classes if c["role"] not in {"table", "external"}]
    sinks = [c for c in classes if c["role"] in {"table", "external"}]
    if len(source) > 12:
        primary_files = {(n.get("file") or "").replace("\\", "/") for n in primary_tree if n.get("file")}
        if primary_link:
            for lk_field in ("fe_file", "be_file"):
                lf = (primary_link.get(lk_field) or "").replace("\\", "/")
                if lf:
                    primary_files.add(lf)
        edge_files = {a for a, _ in edges} | {b for _, b in edges}
        role_rank = {
            "frontend": 0,
            "fe_api": 1,
            "api": 2,
            "service": 3,
            "domain": 4,
            "db": 5,
            "router": 6,
            "core": 7,
        }
        source.sort(
            key=lambda c: (
                0 if c["file"] in primary_files else 1,
                0 if c["file"] in edge_files else 1,
                role_rank.get(c["role"], 8),
                0 if c.get("methods") else 1,
                c["file"],
            )
        )
        source = source[:12]
    classes = source + sinks
    edges |= graph_file_edges(graphs, {c["file"] for c in classes})

    focus_nar = narratives.get(focus_keys[0]) or {}
    return {
        "classes": classes,
        "edges": sorted(edges),
        "tables": tables,
        "externals": externals,
        "file_apis": dict(file_apis),
        "file_pages": dict(file_pages),
        "file_jobs": dict(file_jobs),
        "file_graphql": dict(file_graphql),
        "primary_tree": primary_tree,
        "primary_raw": primary_raw,
        "primary_link": primary_link,
        "focus_key": focus_keys[0],
        "focus_keys": focus_keys,
        "narrative": focus_nar,
        "zh_name": focus_nar.get("zh_name") or focus_keys[0],
    }


def git_facts(codemap: dict[str, Any]) -> str:
    parts: list[str] = []
    if codemap.get("mode") == "fullstack":
        for label, side in (("后端", "backend"), ("前端", "frontend")):
            g = (codemap.get(side) or {}).get("git") or {}
            if g.get("commit"):
                parts.append(f"{label} {g.get('branch') or '-'}@{g.get('commit')}")
    else:
        g = codemap.get("git") or {}
        if g.get("commit"):
            parts.append(f"{g.get('branch') or '-'}@{g.get('commit')}")
    when = codemap.get("generated_at") or ""
    base = " · ".join(parts) if parts else "工作区没有 git 提交记录"
    return f"{base} · 扫描于 {when}" if when else base


def style_for(scenario: str, role: str, status: str | None) -> tuple[str, str, str]:
    """Return tree badge, doc badge, mermaid class (newc/oldc/extc/warnc/errc)."""
    if scenario in {"s2", "s4"}:
        if status == "A":
            return "new", "新增", "newc"
        if status == "D":
            return "mod", "调整", "warnc"
        if status == "M":
            return "mod", "调整", "newc"
        if role == "external":
            return "old", "复用", "extc"
        return "old", "复用", "oldc"
    if role == "external":
        return "old", "复用", "extc"
    if role in {"table", "db"}:
        return "old", "复用", "oldc"
    if scenario == "s5":
        if role in {"frontend", "router", "fe_api", "api"}:
            return "new", "新增", "newc"
        if role in {"service", "domain"}:
            return "mod", "调整", "newc"
        return "old", "复用", "oldc"
    if scenario == "s1":
        if role in {"service", "domain"}:
            return "mod", "调整", "newc"
        return "new", "新增", "newc"
    # s3: planned units are new; tables/externals already returned.
    return "new", "新增", "newc"


def mark_new(label: str, mclass: str) -> str:
    if mclass == "newc" and "🆕" not in label:
        return label + " 🆕"
    return label


def graph_file_edges(graphs: list[dict[str, Any]], files: set[str]) -> set[tuple[str, str]]:
    edges: set[tuple[str, str]] = set()
    for graph in graphs:
        id_file: dict[str, str] = {}
        for n in graph.get("nodes") or []:
            if n.get("id"):
                id_file[n["id"]] = (n.get("source_file") or "").replace("\\", "/")
        for e in graph.get("links") or []:
            if (e.get("relation") or "") not in {"calls", "imports", "imports_from", "dynamic_import"}:
                continue
            sf = id_file.get(e.get("source"), "")
            tf = id_file.get(e.get("target"), "")
            if sf in files and tf in files and sf != tf:
                edges.add((sf, tf))
    return edges


def class_by_file(classes: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {c["file"]: c for c in classes if c["role"] not in {"table", "external"}}


def build_overview(classes: list[dict[str, Any]], edges: list[tuple[str, str]], styles: dict[str, str]) -> str:
    used: set[str] = set()
    ids = {c["token"]: node_id(c["token"], used) for c in classes}
    lines = ["flowchart LR", CLASSDEFS, ""]
    for role in ROLE_ORDER:
        group = sorted((c for c in classes if c["role"] == role), key=lambda c: (c["file"], c["token"]))
        if not group:
            continue
        sid = node_id("sg_" + role, used)
        lines.append(f'    subgraph {sid}["{mermaid_text(ROLE_PKG[role])}"]')
        lines.append("        direction TB")
        for c in group:
            bits = [mark_new(c["name"], styles[c["token"]])]
            bits.append(c["token"])
            for m in c["methods"]:
                bits.append(m["token"])
            label = "<br/>".join(mermaid_text(b) for b in bits)
            lines.append(f"        {ids[c['token']]}[{json_quote(label)}]")
        lines.append("    end")
    seen_e: set[tuple[str, str]] = set()
    by_file = class_by_file(classes)
    for a, b in sorted(edges):
        ca, cb = by_file.get(a), by_file.get(b)
        if not ca or not cb or ca["token"] not in ids or cb["token"] not in ids:
            continue
        pair = (ids[ca["token"]], ids[cb["token"]])
        if pair in seen_e or pair[0] == pair[1]:
            continue
        seen_e.add(pair)
        lines.append(f"    {pair[0]} --> {pair[1]}")
    # Sink edges: anchor tables to db/repository first, externals to service/api first.
    sinks = sorted((c for c in classes if c["role"] in {"table", "external"}), key=lambda c: (c["role"], c["token"]))
    callers = [c for c in classes if c["role"] in {"service", "db", "api"}]
    if callers and sinks:
        table_anchor = (
            next((c for c in callers if c["role"] == "db"), None)
            or next((c for c in callers if c["role"] == "service"), None)
            or callers[0]
        )
        ext_anchor = (
            next((c for c in callers if c["role"] == "service"), None)
            or next((c for c in callers if c["role"] == "api"), None)
            or callers[0]
        )
        for sk in sinks:
            anchor = table_anchor if sk["role"] == "table" else ext_anchor
            pair = (ids[anchor["token"]], ids[sk["token"]])
            if pair not in seen_e:
                seen_e.add(pair)
                lines.append(f"    {pair[0]} --> {pair[1]}")
    if not seen_e and len(classes) >= 2:
        ordered = [c for c in classes if c["token"] in ids]
        for prev_cls, next_cls in zip(ordered, ordered[1:], strict=False):
            lines.append(f"    {ids[prev_cls['token']]} --> {ids[next_cls['token']]}")
    buckets: dict[str, list[str]] = defaultdict(list)
    for c in classes:
        buckets[styles[c["token"]]].append(ids[c["token"]])
    lines.append("")
    for mclass, nids in sorted(buckets.items()):
        if nids:
            lines.append(f"    class {','.join(nids)} {mclass}")
    return "\n".join(lines)


def json_quote(label: str) -> str:
    return '"' + label.replace('"', "'") + '"'


def build_sequence(model: dict[str, Any], styles: dict[str, str]) -> str:
    classes = model["classes"]
    by_file = class_by_file(classes)
    link = model["primary_link"] or {}
    role_pid = {
        "frontend": "Page",
        "router": "Router",
        "fe_api": "Api",
        "api": "Route",
        "service": "Svc",
        "domain": "Dom",
        "db": "Repo",
        "core": "Core",
    }
    participants: list[dict[str, str]] = []
    messages: list[tuple[str, str, str]] = []

    def add_part(pid: str, label: str) -> None:
        if any(p["id"] == pid for p in participants) or len(participants) >= 7:
            return
        participants.append({"id": pid, "label": label})

    def pid_of(cls: dict[str, Any]) -> str:
        return role_pid.get(cls["role"], "Core")

    fe_file = (link.get("fe_file") or "").replace("\\", "/")
    fe_cls = by_file.get(fe_file)
    page = next(
        (
            by_file[a]
            for a, b in model["edges"]
            if b == fe_file and a in by_file and by_file[a]["role"] == "frontend"
        ),
        None,
    )
    if page:
        add_part("Page", mark_new(page["name"], styles[page["token"]]))
    if fe_cls and fe_cls["role"] == "fe_api":
        add_part("Api", mark_new(fe_cls["name"], styles[fe_cls["token"]]))
    if page and fe_cls:
        caller = page["methods"][0]["token"] if page["methods"] else page["token"]
        messages.append(("Page", "Api" if any(p["id"] == "Api" for p in participants) else "Route", caller))
    if fe_cls and link.get("fe_handler"):
        dst = "Route" if any(True for c in classes if c["role"] == "api") else "Svc"
        src = "Api" if any(p["id"] == "Api" for p in participants) else "Page"
        if any(p["id"] == src for p in participants):
            path = (link.get("method") or "") + " " + (link.get("be_path") or link.get("fe_url") or "")
            messages.append((src, dst, f"{fe_cls['token']}.{norm_symbol(link.get('fe_handler') or '')} {path}".strip()))

    def walk(node: dict[str, Any] | None, parent: dict[str, Any] | None) -> None:
        if not node or node.get("folded"):
            return
        sf = (node.get("file") or "").replace("\\", "/")
        cls = by_file.get(sf)
        if cls and parent is not None:
            pfile = (parent.get("file") or "").replace("\\", "/")
            pcls = by_file.get(pfile)
            if pcls and pcls["token"] != cls["token"]:
                sym = norm_symbol(node.get("symbol") or "")
                tok = f"{cls['token']}.{sym}" if sym else cls["token"]
                add_part(pid_of(pcls), mark_new(pcls["name"], styles[pcls["token"]]))
                add_part(pid_of(cls), mark_new(cls["name"], styles[cls["token"]]))
                messages.append((pid_of(pcls), pid_of(cls), tok))
        for ch in node.get("children") or []:
            walk(ch, node)

    walk(model.get("primary_raw"), None)
    ext = next((c for c in classes if c["role"] == "external"), None)
    if ext:
        ext_keywords = (
            "notify",
            "send",
            "publish",
            "emit",
            "webhook",
            "http",
            "request",
            "fetch",
            "llm",
            "chat",
            "upload",
            "sync",
            "invoke",
            "dispatch",
            "push",
            "mail",
            "sms",
            "call",
        )
        ext_caller_pid = ""
        ext_method: dict[str, Any] | None = None
        for kw in ext_keywords:
            for role_name in ("service", "domain", "api"):
                pid = role_pid[role_name]
                if not any(p["id"] == pid for p in participants):
                    continue
                hit = next(
                    (
                        m
                        for c in classes
                        if c["role"] == role_name
                        for m in c["methods"]
                        if kw in m["name"].lower()
                    ),
                    None,
                )
                if hit:
                    ext_caller_pid = pid
                    ext_method = hit
                    break
            if ext_method:
                break
        if ext_method and ext_caller_pid:
            add_part("ExtN", ext["name"])
            messages.append((ext_caller_pid, "ExtN", ext_method["token"]))
    tbl_sink = next((c for c in classes if c["role"] == "table"), None)
    if tbl_sink and any(p["id"] == "Repo" for p in participants) and len(participants) < 7:
        add_part("DB", tbl_sink["name"])
        messages.append(("Repo", "DB", tbl_sink["token"]))
    if len(participants) < 2 and classes:
        c0 = next(c for c in classes if c["role"] not in {"table", "external"})
        add_part("User", "调用方")
        add_part(pid_of(c0), mark_new(c0["name"], styles[c0["token"]]))
        if not messages:
            messages.append(("User", pid_of(c0), c0["token"]))

    known = {p["id"] for p in participants}
    lines = ["sequenceDiagram", "    autonumber"]
    for p in participants:
        lines.append(f"    participant {p['id']} as {json_quote(mermaid_text(p['label']))}")
    emitted: set[tuple[str, str, str]] = set()
    for src, dst, text in messages:
        if src not in known or dst not in known or src == dst:
            continue
        key = (src, dst, text)
        if key in emitted:
            continue
        emitted.add(key)
        lines.append(f"    {src}->>{dst}: {mermaid_text(text)}")
    if len(lines) <= 2 + len(participants) and len(participants) >= 2:
        lines.append(f"    {participants[0]['id']}->>{participants[1]['id']}: {mermaid_text(participants[1]['label'])}")
    return "\n".join(lines)


def build_flow(model: dict[str, Any], styles: dict[str, str], scenario: str) -> str:
    narrative = model["narrative"] or {}
    classes = model["classes"]
    used: set[str] = set()
    lines = ["flowchart TB", CLASSDEFS, ""]
    flow_steps = [s for s in (narrative.get("flow") or []) if isinstance(s, dict)]
    nodes: list[tuple[str, str, str]] = []  # id, label, class

    def tokens_for_step(step: dict[str, Any]) -> list[str]:
        found: list[str] = []
        codes = step.get("code") or []
        if isinstance(codes, dict):
            codes = [codes]
        for c in codes:
            if not isinstance(c, dict) or not c.get("symbol"):
                continue
            sym = norm_symbol(c["symbol"])
            for cls in classes:
                if c.get("file") and not file_matches(c["file"], cls["file"]):
                    continue
                if any(m["name"] == sym for m in cls["methods"]) or cls["name"] == sym:
                    tok = next((m["token"] for m in cls["methods"] if m["name"] == sym), cls["token"])
                    if tok not in found:
                        found.append(tok)
        return found[:4]

    if flow_steps:
        flow_edges: list[str] = []
        step_seq = [0]

        def emit_sequence(items: list[dict[str, Any]], incoming: str) -> tuple[str, str]:
            """Emit nodes and edges for a sequence of steps; return (first_id, last_id)."""
            first_id = ""
            prev_id = incoming
            for step in items:
                if not isinstance(step, dict):
                    continue
                kind = step.get("kind") or "step"
                if kind == "loop":
                    inner = [s for s in (step.get("steps") or []) if isinstance(s, dict)]
                    if inner:
                        loop_first, loop_last = emit_sequence(inner, prev_id)
                        if loop_first and not first_id:
                            first_id = loop_first
                        if loop_first and loop_last:
                            loop_lbl = mermaid_text(step.get("title") or "重复")[:16]
                            flow_edges.append(f"    {loop_last} -.->|{loop_lbl}| {loop_first}")
                            prev_id = loop_last
                        continue
                step_seq[0] += 1
                idx = step_seq[0]
                extra = "<br/>".join(mermaid_text(t) for t in tokens_for_step(step))
                if kind == "decision":
                    q = mermaid_text(step.get("question") or step.get("title") or "判断")
                    did = node_id(f"D{idx}", used)
                    nodes.append((did, q, "warnc"))
                    yes = mermaid_text(step.get("yes") or "是")
                    no = mermaid_text(step.get("no") or "否")
                    yes_edge = mermaid_text(step.get("yes_label") or "是") or "是"
                    no_edge = mermaid_text(step.get("no_label") or "否") or "否"
                    yid = node_id(f"Y{idx}", used)
                    nid_ = node_id(f"N{idx}", used)
                    ylab = yes + (("<br/>" + extra) if extra else "")
                    nodes.append((yid, ylab, "newc"))
                    nodes.append((nid_, no, "errc"))
                    if not first_id:
                        first_id = did
                    if prev_id:
                        flow_edges.append(f"    {prev_id} --> {did}")
                    flow_edges.append(f"    {did} -->|{yes_edge}| {yid}")
                    flow_edges.append(f"    {did} -->|{no_edge}| {nid_}")
                    prev_id = yid
                else:
                    title = mermaid_text(step.get("title") or f"步骤{idx}")
                    sid = node_id(f"S{idx}", used)
                    label = mark_new(title, "newc") + (("<br/>" + extra) if extra else "")
                    nodes.append((sid, label, "newc"))
                    if not first_id:
                        first_id = sid
                    if prev_id:
                        flow_edges.append(f"    {prev_id} --> {sid}")
                    prev_id = sid
            return first_id, prev_id

        _, prev = emit_sequence(flow_steps, "")
        for nid, label, _m in nodes:
            if nid.startswith("D") or re.match(r"D\d", nid):
                lines.append(f"    {nid}{{{json_quote(label)}}}")
            else:
                lines.append(f"    {nid}[{json_quote(label)}]")
        lines.extend(flow_edges)
        pitfall_labels: list[str] = []
        for raw_p in narrative.get("pitfalls") or []:
            if isinstance(raw_p, dict):
                lbl = mermaid_text(raw_p.get("title") or raw_p.get("desc") or "")
            elif isinstance(raw_p, str):
                lbl = mermaid_text(raw_p)
            else:
                lbl = ""
            if lbl and lbl not in pitfall_labels:
                pitfall_labels.append(lbl)
        if pitfall_labels and prev:
            for p_idx, plabel in enumerate(pitfall_labels[:2], 1):
                pid = node_id("Pit" if p_idx == 1 else f"Pit{p_idx}", used)
                lines.append(f"    {pid}[{json_quote(plabel)}]")
                lines.append(f"    {prev} -->|失败| {pid}")
                nodes.append((pid, plabel, "errc"))
    else:
        # Linear chain from the call tree when there is no narrative flow.
        chain_nodes: list[str] = []
        seen_tok: set[str] = set()
        for n in model["primary_tree"]:
            sf = (n.get("file") or "").replace("\\", "/")
            cls = class_by_file(classes).get(sf)
            if not cls:
                continue
            sym = norm_symbol(n.get("symbol") or "")
            tok = f"{cls['token']}.{sym}" if sym else cls["token"]
            if tok in seen_tok:
                continue
            seen_tok.add(tok)
            nid = node_id(tok, used)
            mclass = styles.get(cls["token"], "newc")
            label = mark_new(tok, mclass if mclass == "newc" else "newc")
            lines.append(f"    {nid}[{json_quote(mermaid_text(label))}]")
            chain_nodes.append(nid)
            nodes.append((nid, label, "newc" if mclass == "newc" else mclass))
        for a, b in zip(chain_nodes, chain_nodes[1:], strict=False):
            lines.append(f"    {a} --> {b}")
        if not chain_nodes and classes:
            nid = node_id(classes[0]["token"], used)
            lines.append(f"    {nid}[{json_quote(mermaid_text(mark_new(classes[0]['name'], 'newc')))}]")
            nodes.append((nid, classes[0]["name"], "newc"))

    ext = next((c for c in classes if c["role"] == "external"), None)
    if ext and scenario != "s2":
        eid = node_id(ext["token"], used)
        ext_label = mermaid_text(ext["name"])
        if ext["token"] not in ext_label:
            ext_label = ext_label + "<br/>" + mermaid_text(ext["token"])
        lines.append(f"    {eid}[{json_quote(ext_label)}]")
        anchor = next((nid for nid, _label, mclass in reversed(nodes) if mclass == "newc"), "")
        if anchor:
            lines.append(f"    {anchor} -.-> {eid}")
        nodes.append((eid, ext["token"], "extc"))

    buckets: dict[str, list[str]] = defaultdict(list)
    for nid, _label, mclass in nodes:
        buckets[mclass].append(nid)
    lines.append("")
    for mclass, nids in buckets.items():
        # decision ids were also given a shape; class them
        if nids:
            lines.append(f"    class {','.join(dict.fromkeys(nids))} {mclass}")
    return "\n".join(lines)


def li(title: str, body: str) -> str:
    return f"<li><b>{esc(title)}</b>：{esc(body)}</li>"


def build_docs_and_tree(
    model: dict[str, Any],
    styles: dict[str, tuple[str, str, str]],
    scenario: str,
    diff: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    narrative = model["narrative"] or {}
    classes = [c for c in model["classes"]]
    docs: list[dict[str, Any]] = []
    by_role: dict[str, list[dict[str, Any]]] = defaultdict(list)

    rules = [r for r in (narrative.get("rules") or []) if isinstance(r, dict)]
    pitfalls = [p for p in (narrative.get("pitfalls") or []) if isinstance(p, dict)]
    file_apis: dict[str, list[str]] = model.get("file_apis") or {}
    file_pages: dict[str, list[str]] = model.get("file_pages") or {}
    file_jobs: dict[str, list[str]] = model.get("file_jobs") or {}
    file_graphql: dict[str, list[str]] = model.get("file_graphql") or {}
    callers: dict[str, set[str]] = defaultdict(set)
    callees: dict[str, set[str]] = defaultdict(set)
    by_file = class_by_file(classes)
    for a, b in model["edges"]:
        if a in by_file and b in by_file:
            callers[b].add(by_file[a]["name"])
            callees[a].add(by_file[b]["name"])

    for c in classes:
        tree_b, doc_b, mclass = styles[c["token"]]
        did = slugify(c["token"])
        used_ids = {d["id"] for d in docs}
        if did in used_ids:
            did = f"{did}-{len(docs)+1}"
        c["doc"] = did
        c["tree_b"] = tree_b
        c["doc_b"] = doc_b
        c["mclass"] = mclass
        bits: list[str] = []
        if c["role"] == "table":
            ops = "/".join(model["tables"].get(c["name"]) or []) or "R/W"
            desc = ""
            for t in narrative.get("tables") or []:
                if isinstance(t, dict) and t.get("name") == c["name"]:
                    desc = t.get("desc") or ""
            bits.append(li("定位", desc or f"调用链读写的数据表，操作 {ops}"))
            bits.append(li("落点", f"表 {c['name']} · {ops}"))
        elif c["role"] == "external":
            bits.append(li("定位", "调用链末端的外部依赖，图上用蓝色标出"))
            bits.append(li("名称", c["name"]))
        else:
            if c["role"] == "service" and narrative.get("one_liner"):
                bits.append(li("定位", narrative["one_liner"]))
            else:
                bits.append(li("定位", f"{ROLE_PKG.get(c['role'], '代码')}，{c['file']}"))
            bits.append(li("文件", c["file"]))
            if c["role"] == "api" and file_apis.get(c["file"]):
                bits.append(li("接口", "、".join(file_apis[c["file"]][:4])))
            if c["role"] == "frontend" and file_pages.get(c["file"]):
                bits.append(li("页面路由", "、".join(file_pages[c["file"]][:4])))
            if file_jobs.get(c["file"]):
                bits.append(li("异步任务", "、".join(file_jobs[c["file"]][:4])))
            if file_graphql.get(c["file"]):
                bits.append(li("GraphQL", "、".join(file_graphql[c["file"]][:4])))
            if c["methods"]:
                shown = "、".join(m["name"] for m in c["methods"][:6])
                extra = f"（另有 {c['omitted']} 个符号未展开）" if c["omitted"] else ""
                bits.append(li("符号", shown + extra))
            if callees.get(c["file"]):
                bits.append(li("调出", "、".join(sorted(callees[c["file"]]))))
            if callers.get(c["file"]):
                bits.append(li("调入", "、".join(sorted(callers[c["file"]]))))
            def _matches_item_code(item: dict[str, Any], target_file: str) -> bool:
                code = item.get("code")
                refs = code if isinstance(code, list) else ([code] if isinstance(code, dict) else [])
                return any(isinstance(ref, dict) and file_matches(ref.get("file") or "", target_file) for ref in refs)

            matched_rules = [r for r in rules if _matches_item_code(r, c["file"])]
            if matched_rules:
                bits.append(li("规则", matched_rules[0].get("title") or ""))
            matched_pits = [p for p in pitfalls if _matches_item_code(p, c["file"])]
            if matched_pits:
                bits.append(li("容易忽略", matched_pits[0].get("desc") or matched_pits[0].get("title") or ""))
        if scenario == "s3" and c["role"] not in {"table", "external"}:
            bits.append(li("实现顺序", "按导览从契约到数据访问往下写；本图是目标态草稿，不是已另行验证的新设计"))
        if scenario in {"s2", "s4"} and diff is not None:
            st = diff["files"].get(c["file"])
            if st:
                stat = diff["numstat"].get(c["file"]) or {}
                bits.append(li("diff", f"{st}  +{stat.get('add', 0)} / -{stat.get('del', 0)}"))
            if scenario == "s4":
                bits.append(li("评审", "对照意图、实现和失败分支。这里不自动给出合并结论"))
        if scenario in {"s2", "s4"} and diff and diff.get("subjects") and c == classes[0]:
            bits.append(li("提交说明", "；".join(diff["subjects"][:4])))
        # Keep 4-6 items when we have them; at least 2.
        while len(bits) < 2:
            bits.append(li("来源", "静态调用链"))
        docs.append(
            {
                "id": did,
                "b": doc_b,
                "t": esc(f"{c['name']} — {ROLE_PKG.get(c['role'], '代码')}"),
                "f": esc(c["file"]),
                "body": "<ul>" + "".join(bits[:6]) + "</ul>",
            }
        )
        by_role[c["role"]].append(c)

    tree: list[dict[str, Any]] = []
    project = model.get("project") or model["zh_name"]
    module_children = []
    for role in ROLE_ORDER:
        group = by_role.get(role) or []
        if not group:
            continue
        pkg_children = []
        for c in group:
            methods = []
            for m in c["methods"]:
                label = m["name"] + ("：" + m["blurb"] if m["blurb"] else "()")
                methods.append(
                    {
                        "t": "method",
                        "n": esc(label),
                        "b": c["tree_b"],
                        "doc": c["doc"],
                        "kw": [m["token"]],
                    }
                )
            node: dict[str, Any] = {
                "t": "class",
                "n": esc(c["name"]),
                "b": c["tree_b"],
                "doc": c["doc"],
                "kw": [c["token"]],
            }
            if methods:
                node["children"] = methods
            pkg_children.append(node)
        module_children.append({"t": "pkg", "n": esc(ROLE_PKG[role]), "children": pkg_children})
    tree.append({"t": "module", "n": esc(project), "children": module_children})
    return tree, docs


def reconcile_tour(tree: list[dict[str, Any]], tour: list[dict[str, Any]]) -> None:
    """Drop tour links whose fragment is not a substring of a rendered node name.

    Node names are HTML-escaped because the template assigns them with
    innerHTML. A fragment that only matches the raw name would fail
    validate-map.js and would not highlight a row.
    """
    flat_names: list[str] = []

    def walk(nodes: list[dict[str, Any]]) -> None:
        for node in nodes:
            flat_names.append(node.get("n") or "")
            walk(node.get("children") or [])

    walk(tree)
    for stop in tour:
        fragment = stop.get("tree")
        if fragment and not any(fragment in name for name in flat_names):
            stop["tree"] = None


def build_tour(classes: list[dict[str, Any]], scenario: str, model: dict[str, Any], diff: dict[str, Any] | None) -> list[dict[str, Any]]:
    narrative = model["narrative"] or {}
    zh = model["zh_name"]

    def stop(tab: str, tree: str | None, sl: str, title: str, text: str) -> dict[str, Any]:
        # title and sl are interpolated into HTML attributes / innerHTML.
        # text is built by the caller and may contain the tags we add on purpose.
        short = esc((sl or "")[:6]) or "一站"
        return {"tab": tab, "tree": tree, "sl": short, "title": esc(title), "text": text}

    def find_name(role: str) -> str | None:
        for c in classes:
            if c["role"] == role:
                return c["name"]
        return None

    stops: list[dict[str, Any]] = []
    if scenario == "s3":
        stops.append(stop("over", None, "目标态", "第 1 站 · 目标态草稿",
                          f"这张图按当前已经分析出来的「{esc(zh)}」调用链，反推一份建议实现顺序。它是目标态标注，不是另一份需求文档，也不是已经另行验证的新实现。"))
    elif scenario == "s2":
        base = (diff or {}).get("baseline") or ""
        cur = (diff or {}).get("current") or "HEAD"
        stops.append(stop("over", None, "变更", "第 1 站 · 这次改了什么",
                          f"对比基线 <b>{esc(base)}</b> 到 <b>{esc(cur)}</b>。绿色是本次变更，灰色是被调用但这次没改的邻居。"))
    elif scenario == "s4":
        base = (diff or {}).get("baseline") or ""
        stops.append(stop("over", None, "范围", "第 1 站 · PR 范围",
                          f"只看相对 <b>{esc(base)}</b> 的 diff 以及它们的直接调用邻居。最后一站是评审清单，不是自动合并结论。"))
    elif scenario == "s1":
        stops.append(stop("over", None, "总览", "第 1 站 · 这一章讲什么",
                          f"「{esc(zh)}」从页面走到数据表。先看全景里东西放在哪，再跟着时序看一次调用。"))
    else:
        stops.append(stop("over", None, "总览", "第 1 站 · 一次请求怎么走",
                          f"「{esc(zh)}」的入门图。左树是目录，中间是同一次调用的三张图，右边是落点说明。"))

    plan = [
        ("frontend", "over", "页面", "从页面进入"),
        ("router", "over", "路由", "路由把页面挂上"),
        ("fe_api", "seq", "请求", "前端把请求发出去"),
        ("api", "seq", "接口", "后端接口接住"),
        ("service", "flow", "规则", "业务规则在这里"),
        ("db", "flow", "落表", "读写数据表"),
        ("table", "over", "数据表", "这张表被读写"),
        ("external", "flow", "外部", "调用外部依赖"),
    ]
    changed_files: set[str] = set()
    if scenario in {"s2", "s4"} and diff:
        changed_files = set(diff["files"].keys())
        changed = [c for c in classes if c["file"] in changed_files]
        rest = [c for c in classes if c["file"] not in changed_files and c["role"] not in {"table"}]
        ordered = changed + rest
    elif scenario == "s3":
        ordered = [c for c in classes if c["role"] != "table"]
    else:
        ordered = list(classes)

    seen_names: set[str] = set()
    # Keep S2/S4 changed files ahead of unchanged neighbors, then follow role plan order.
    role_rank = {role: i for i, (role, *_rest) in enumerate(plan)}
    ordered.sort(key=lambda c: (0 if c["file"] in changed_files else 1, role_rank.get(c["role"], 50)))
    n = 2
    for c in ordered:
        if len(stops) >= 9:
            break
        if c["name"] in seen_names:
            continue
        seen_names.add(c["name"])
        meta = next((p for p in plan if p[0] == c["role"]), ("core", "over", "代码", "看这个落点"))
        _role, tab, sl, hint = meta
        method = c["methods"][0]["name"] if c["methods"] else c["name"]
        extra = ""
        if scenario == "s1" and c["role"] == "service" and narrative.get("rules"):
            extra = " 可以对一下规则：" + esc(narrative["rules"][0].get("title") or "")
        if scenario == "s3":
            extra = " 完成标志：这个落点的说明卡里列出的符号都能在图上点亮。"
        stops.append(stop(tab, c["name"], sl, f"第 {n} 站 · {c['name']}", f"{hint}。图上找 <code>{esc(method)}</code>。{extra}"))
        n += 1

    if scenario == "s2":
        base = (diff or {}).get("baseline") or ""
        migrations = (diff or {}).get("migrations") or []
        tail = (
            f"回退基线是 <b>{esc(base)}</b>。本次 diff 里没有单独标出迁移脚本。"
            if not migrations
            else f"回退基线是 <b>{esc(base)}</b>。diff 含这些迁移相关文件：{esc(', '.join(migrations))}。"
        )
        stops.append(stop("over", None, "回退", "最后一站 · 回退", tail + " 可以按左树把变更文件再点一遍。"))
    elif scenario == "s4":
        stops.append(stop("over", None, "清单", "最后一站 · 评审清单",
                          "核对：变更是否只落在说明卡标出的符号上、失败分支有没有被漏掉、测试文件在不在 diff 里。这是关注清单，不是自动给出的合并结论。"))
    elif scenario == "s3":
        rule = ""
        if narrative.get("rules"):
            rule = "对照已有规则：" + esc(narrative["rules"][0].get("title") or "") + "。"
        stops.append(stop("over", None, "验收", "最后一站 · 验收",
                          rule + "按导航从第 1 站走到这里，就是按依赖反推的实现顺序。图仍是目标态草稿。"))
    else:
        stops.append(stop("over", None, "收尾", "最后一站 · 自己点",
                          "导览到这里主链路已经走完。可以搜索左树，或点任意说明卡看三栏连线。"))

    if len(stops) < 6:
        # Add method-level stops that are still real nodes, on a different tab.
        for c in classes:
            if len(stops) >= 6:
                break
            for m in c["methods"]:
                if len(stops) >= 6:
                    break
                if any(s.get("tree") == m["name"] for s in stops):
                    continue
                stops.insert(-1, stop("seq", m["name"], "符号", f"第 {len(stops)} 站 · {m['name']}",
                                       f"这是 <code>{esc(c['name'])}</code> 上的 <code>{esc(m['name'])}</code>，调用链里能看到它。"))
    # Renumber titles loosely; keep first and last. Cap at 10.
    if len(stops) > 10:
        stops = stops[:9] + stops[-1:]
    return stops


def kw_coverage(source: str, classes: list[dict[str, Any]]) -> list[str]:
    missing = []
    for c in classes:
        if c["token"] not in source:
            missing.append(c["token"])
        for m in c["methods"]:
            if m["token"] not in source:
                missing.append(m["token"])
    return missing


def ensure_tokens(over: str, seq: str, flow: str, classes: list[dict[str, Any]]) -> str:
    """Append a flat tail of any token that no diagram contains yet.

    Validator requires every kw to be a substring of some diagram source.
    """
    blob = "\n".join([over, seq, flow])
    missing = []
    for c in classes:
        if c["token"] not in blob:
            missing.append(c["token"])
        for m in c["methods"]:
            if m["token"] not in blob and m["token"] not in missing:
                missing.append(m["token"])
    if not missing:
        return over
    used: set[str] = set(re.findall(r"\bN_[A-Za-z0-9_]+", over))
    lines = [over, ""]
    prev = ""
    for tok in missing:
        nid = node_id("miss_" + tok, used)
        lines.append(f"    {nid}[{json_quote(mermaid_text(tok))}]")
        if prev:
            lines.append(f"    {prev} --> {nid}")
        prev = nid
        lines.append(f"    class {nid} oldc")
    return "\n".join(lines)


def repo_roots(codemap: dict[str, Any], repo: Path) -> list[Path]:
    roots: list[Path] = []
    if codemap.get("mode") == "fullstack":
        for side in ("backend", "frontend"):
            raw = (codemap.get(side) or {}).get("repo")
            if raw:
                roots.append(Path(raw))
    else:
        raw = codemap.get("repo")
        if raw:
            roots.append(Path(raw))
    if repo not in roots:
        roots.append(repo)
    out: list[Path] = []
    for r in roots:
        rr = r.resolve()
        if rr not in out and is_git_repo(rr):
            out.append(rr)
    # Drop a workspace root that already contains a side repo, so the same
    # diff is not recorded once with a prefix and once without.
    return [r for r in out if not any(r != other and other.is_relative_to(r) for other in out)]


def _parse_numstat_path(raw: str) -> str:
    """Resolve git `--numstat` rename notation (`a/{old => new}/b` or `old => new`) to the new path."""
    s = (raw or "").strip()
    if " => " not in s:
        return s
    brace_m = re.match(r"^(.*)\{[^}]* => ([^}]*)\}(.*)$", s)
    if brace_m:
        joined = f"{brace_m.group(1)}{brace_m.group(2)}{brace_m.group(3)}"
        return re.sub(r"/+", "/", joined).lstrip("/")
    return s.split(" => ", 1)[1].strip()


def collect_diff(roots: list[Path], baseline: str, current: str) -> dict[str, Any]:
    """Match extract-diff.sh (two-dot name-status, numstat, subjects, directories).

    Diffs run from the git toplevel. Paths are rewritten to be relative to each
    analyzed repo, so a workspace git root still lines up with feature files.
    """
    files: dict[str, str] = {}
    numstat: dict[str, dict[str, int]] = {}
    subjects: list[str] = []
    add = del_ = 0
    dirs: dict[str, int] = defaultdict(int)
    migrations: list[str] = []
    used_root = ""
    by_top: dict[Path, list[tuple[Path, str]]] = defaultdict(list)
    for root in roots:
        top_raw = git_run(root, "rev-parse", "--show-toplevel").stdout.strip()
        top = Path(top_raw).resolve() if top_raw else root.resolve()
        rel_root = root.resolve()
        try:
            prefix = "" if rel_root == top else rel_root.relative_to(top).as_posix().strip("/")
        except ValueError:
            prefix = ""
        by_top[top].append((rel_root, prefix))
    for top, members in by_top.items():
        # Resolve before diff. A baseline of `--output=/tmp/x` must not reach git diff.
        base_sha = _commit_sha(top, baseline)
        cur_sha = _commit_sha(top, current)
        if not base_sha or not cur_sha:
            continue
        spec = f"{base_sha}..{cur_sha}"
        ns = git_run(top, "diff", "--name-status", spec)
        if ns.returncode != 0 or not ns.stdout.strip():
            continue
        used_root = str(top)

        def locals_for(raw: str, group: list[tuple[Path, str]] = members) -> list[str]:
            raw = raw.replace("\\", "/")
            found: list[str] = []
            for _root, prefix in group:
                if not prefix:
                    found.append(raw)
                    continue
                head = prefix + "/"
                if raw.startswith(head):
                    found.append(raw[len(head):])
            return found

        for line in ns.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            status = parts[0]
            for path in locals_for(parts[-1]):
                if status.startswith(("R", "C")):
                    files[path] = "M"
                else:
                    letter = status[:1]
                    if letter in {"A", "M", "D"}:
                        files[path] = letter
                dirs[str(Path(path).parent)] += 1
                if "migrat" in path.lower():
                    migrations.append(path)
        nt = git_run(top, "diff", "--numstat", spec)
        for line in nt.stdout.splitlines():
            cols = line.split("\t")
            if len(cols) < 3:
                continue
            ai = int(cols[0]) if cols[0].isdigit() else 0
            di = int(cols[1]) if cols[1].isdigit() else 0
            for path in locals_for(_parse_numstat_path(cols[2])):
                numstat[path] = {"add": ai, "del": di}
                add += ai
                del_ += di
        lg = git_run(top, "log", "--format=%s", spec)
        for line in lg.stdout.splitlines():
            line = line.strip()
            if line and line not in subjects:
                subjects.append(line)
    if not files:
        raise SystemExit(
            f"no git diff between {baseline}..{current}. "
            "S2/S4 need a baseline ref that differs from the current ref, in a repo analyze recorded."
        )
    return {
        "baseline": baseline,
        "current": current,
        "root": used_root,
        "files": files,
        "numstat": numstat,
        "add": add,
        "del": del_,
        "subjects": subjects[:8],
        "dirs": dict(sorted(dirs.items(), key=lambda kv: -kv[1])[:12]),
        "migrations": migrations,
    }


def apply_diff(model: dict[str, Any], diff: dict[str, Any]) -> dict[str, Any]:
    """Keep changed files plus one-hop call neighbors. Drop unrelated classes."""
    changed = set(diff["files"])
    by_file = class_by_file(model["classes"])
    changed_files = {path for path in by_file if path in changed}
    neighbors: set[str] = set()
    for a, b in model["edges"]:
        if a in changed_files and b in by_file:
            neighbors.add(b)
        if b in changed_files and a in by_file:
            neighbors.add(a)
    keep_files = changed_files | neighbors
    # Changed paths that were not in the call graph still get a node.
    classes = []
    for c in model["classes"]:
        if c["role"] in {"table", "external"}:
            if keep_files:
                classes.append(c)
            continue
        if c["file"] in keep_files:
            classes.append(c)
    known = {c["file"] for c in classes}
    for path, _status in diff["files"].items():
        if path in known or Path(path).name.startswith("."):
            continue
        if not _SOURCE_EXT_RE.search(path):
            continue
        token = slugify(path).replace("-", "_")
        classes.insert(0, {
            "token": token,
            "name": Path(path).name,
            "file": path,
            "role": map_role(path),
            "feature": model["focus_key"],
            "methods": [],
            "omitted": 0,
        })
    if not any(c["role"] not in {"table", "external"} for c in classes):
        raise SystemExit("diff does not touch any mapped source file")
    model = dict(model)
    model["classes"] = classes
    model["edges"] = [e for e in model["edges"] if e[0] in keep_files and e[1] in keep_files]
    return model


def project_name(codemap: dict[str, Any], overview: dict[str, Any]) -> str:
    if overview.get("title"):
        return str(overview["title"])
    if codemap.get("mode") == "fullstack":
        be = (codemap.get("backend") or {}).get("repo_name") or "backend"
        fe = (codemap.get("frontend") or {}).get("repo_name") or "frontend"
        return f"{be} × {fe}"
    return str(codemap.get("repo_name") or "repo")


def build_payload(
    codemap: dict[str, Any],
    overview: dict[str, Any],
    narratives: dict[str, dict[str, Any]],
    scenario: str,
    feature: str | None,
    diff: dict[str, Any] | None,
    slug: str | None,
) -> dict[str, Any]:
    model = collect_model(codemap, narratives, feature, scenario)
    if scenario in {"s2", "s4"}:
        if not diff:
            raise SystemExit("S2/S4 require a git baseline")
        model = apply_diff(model, diff)
    model["project"] = project_name(codemap, overview)
    model["zh_name"] = (model["narrative"] or {}).get("zh_name") or model["zh_name"]

    styles_full: dict[str, tuple[str, str, str]] = {}
    styles: dict[str, str] = {}
    for c in model["classes"]:
        status = (diff or {}).get("files", {}).get(c["file"]) if diff else None
        if c["role"] in {"table", "external"} and scenario in {"s2", "s4"}:
            status = None
        tb, db, mc = style_for(scenario, c["role"], status)
        styles_full[c["token"]] = (tb, db, mc)
        styles[c["token"]] = mc

    over = build_overview(model["classes"], model["edges"], styles)
    seq = build_sequence(model, styles)
    flow = build_flow(model, styles, scenario)
    over = ensure_tokens(over, seq, flow, model["classes"])
    for src_name, src in (("over", over), ("seq", seq), ("flow", flow)):
        if "`" in src or "${" in src or re.search(r"</script", src, re.I):
            raise SystemExit(f"{src_name} diagram contains a character the template cannot inline")

    tree, docs = build_docs_and_tree(model, styles_full, scenario, diff)
    tour = build_tour(model["classes"], scenario, model, diff)
    # Tour tree fragments must match a rendered node name. Method stops use the
    # method name, which is a prefix of "name：blurb" or "name()".
    reconcile_tour(tree, tour)

    facts = git_facts(codemap)
    zh = model["zh_name"]
    if scenario == "s1":
        h1 = f"{zh} 教学章节"
        subtitle = f"场景 <b>S1</b> · 顺着主链路看懂这一章 · {esc(facts)}"
        doc_cap = "章节说明"
        welcome = f"教学章节 · {esc(zh)}"
    elif scenario == "s2":
        h1 = f"{zh} 迭代对比"
        subtitle = f"场景 <b>S2</b> · 基线 <b>{esc(diff['baseline'] if diff else '')}</b><i>→</i><b>{esc(diff['current'] if diff else '')}</b> · {esc(facts)}"
        doc_cap = f"变更说明 · vs {diff['baseline'] if diff else ''}"
        welcome = f"迭代对比 · {esc(zh)}"
    elif scenario == "s3":
        h1 = f"{zh} 需求蓝图"
        subtitle = f"场景 <b>S3</b> · <b>目标态 / 建议实现顺序</b>，由当前已分析调用链反推，不是独立需求文档，也不是已验证的新实现 · {esc(facts)}"
        doc_cap = "目标态说明 · 非已实施"
        welcome = f"目标态草稿 · {esc(zh)}"
    elif scenario == "s4":
        h1 = f"{zh} PR 讲解"
        subtitle = f"场景 <b>S4</b> · 基线 <b>{esc(diff['baseline'] if diff else '')}</b><i>→</i><b>{esc(diff['current'] if diff else '')}</b> · 评审清单不是自动合并结论 · {esc(facts)}"
        doc_cap = f"评审说明 · vs {diff['baseline'] if diff else ''}"
        welcome = f"PR 讲解 · {esc(zh)}"
    else:
        h1 = f"{zh} 架构导览"
        subtitle = f"场景 <b>S5</b> · 一次请求的生命周期 · {esc(facts)}"
        doc_cap = "模块说明"
        welcome = f"架构导览 · {esc(zh)}"

    if diff:
        n_add = sum(1 for s in diff["files"].values() if s == "A")
        n_mod = sum(1 for s in diff["files"].values() if s == "M")
        n_del = sum(1 for s in diff["files"].values() if s == "D")
        stats = [
            {"num": str(n_add), "lbl": "新增文件"},
            {"num": str(n_mod + n_del), "lbl": "调整或删除", "amber": True},
            {"num": f"+{diff['add']}", "lbl": f"/ -{diff['del']} 行"},
        ]
    else:
        stats = [
            {"num": str(len(model["focus_keys"])), "lbl": "业务模块"},
            {"num": str(len([c for c in model["classes"] if c["role"] not in {"table", "external"}])), "lbl": "代码落点"},
            {"num": str(len(model["tables"])), "lbl": "数据表", "amber": True},
        ]

    slug_value = map_slug(slug, model["focus_key"], scenario)
    meta = {
        "title": f"{h1} · codemap",
        "h1": h1,
        "subtitle": subtitle,
        "stats": stats,
        "project": model["project"][:80],
        "docCap": doc_cap[:40],
        "slug": slug_value,
        "welcomeSub": welcome,
        "welcomeItems": [
            {"icon": "🧭", "html": "点上方<b>「跟着流程走」</b>，按站点看完这条主线"},
            {"icon": "🔍", "html": "左侧工程树可以<b>搜索、折叠</b>"},
            {"icon": "🔗", "html": "点树、图或说明卡，另外两栏会高亮，并画出连线"},
        ],
    }
    return {
        "meta": meta,
        "tabs": ["over", "seq", "flow"],
        "over": over,
        "seq": seq,
        "flow": flow,
        "tree": tree,
        "docs": docs,
        "tour": tour,
    }


def resolve_baseline(roots: list[Path], baseline: str | None, scenario: str) -> str:
    if baseline:
        # Keep the caller's name for the map subtitle. collect_diff resolves
        # it to a SHA in each repo before any diff command.
        if not any(_commit_sha(root, baseline) for root in roots):
            raise SystemExit(f"git ref {baseline.strip()!r} is not a commit")
        return baseline.strip()
    if scenario != "s4":
        raise SystemExit("S2 requires --baseline <git-ref>. S4 defaults to origin/main, main, origin/master, or master.")
    for root in roots:
        for cand in ("origin/main", "main", "origin/master", "master"):
            if git_run(root, "rev-parse", "--verify", "--quiet", "--end-of-options", cand).returncode == 0:
                return cand
    raise SystemExit("S4 could not find origin/main, main, origin/master, or master. Pass --baseline.")


def run_build(data_path: Path, out_dir: Path, force: bool, slug: str | None) -> str:
    if not BUILD_MAP.is_file():
        raise SystemExit(f"vendored build-map.mjs is missing: {BUILD_MAP}")
    node_bin = shutil.which("node")
    if not node_bin:
        raise SystemExit("node is required to build the three-pane map (vendor/xfg-coding-map/scripts/build-map.mjs)")
    try:
        node = subprocess.run([node_bin, "--version"], capture_output=True, text=True)
    except OSError as exc:
        raise SystemExit(
            f"node is required to build the three-pane map (vendor/xfg-coding-map/scripts/build-map.mjs): {exc}"
        ) from exc
    if node.returncode != 0:
        raise SystemExit("node is required to build the three-pane map (vendor/xfg-coding-map/scripts/build-map.mjs)")
    cmd = [node_bin, str(BUILD_MAP), "--data", str(data_path), "--out", str(out_dir)]
    if slug:
        cmd.extend(["--slug", slug])
    if force:
        cmd.append("--force")
    try:
        timeout_sec = max(5, int(os.environ.get("CODEMAP_XFG_TIMEOUT", "120")))
    except ValueError:
        timeout_sec = 120
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
        )
    except subprocess.TimeoutExpired as exc:
        raise SystemExit(
            f"build-map.mjs timed out after {timeout_sec}s (override via CODEMAP_XFG_TIMEOUT)"
        ) from exc
    output = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0:
        raise SystemExit(output.strip() or "build-map.mjs failed")
    return output


def _read_json_object(path: Path, label: str) -> dict[str, Any]:
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"failed to read {label} JSON ({path}): {exc}") from exc
    if not isinstance(parsed, dict):
        raise SystemExit(f"invalid {label} JSON ({path}): root must be an object")
    return parsed


def generate(
    repo: Path,
    out_dir: Path,
    *,
    scenario: str = "s5",
    feature: str | None = None,
    baseline: str | None = None,
    current: str = "HEAD",
    data_file: Path | None = None,
    force: bool = False,
    slug: str | None = None,
) -> dict[str, Any]:
    scenario = scenario.lower()
    if scenario not in SCENARIOS:
        raise SystemExit(f"unknown scenario {scenario}. Use one of: {', '.join(SCENARIOS)}")
    if slug is not None:
        slug = require_slug(slug, "--slug")

    if data_file:
        payload = _read_json_object(data_file, "--data")
        raw_slug = slug or (payload.get("meta") or {}).get("slug") or "hand-map"
        slug_value = require_slug(str(raw_slug), "--slug" if slug else "meta.slug")
        map_dir = allocate_map_dir(out_dir, slug_value)
        map_dir.mkdir(parents=True, exist_ok=True)
        # Hand JSON is already the contract. Copy it next to the HTML so the
        # intermediate stays with the deliverable.
        dest = map_dir / f"{slug_value}.json"
        if data_file.resolve() != dest.resolve():
            dest.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        log = run_build(data_file if data_file.resolve() != dest.resolve() else dest, map_dir, force, slug_value)
        return {
            "scenario": scenario,
            "slug": slug_value,
            "json": str(dest),
            "html": str(map_dir / f"{slug_value}.html"),
            "dir": str(map_dir),
            "log": log,
            "hand": True,
        }

    cm_path = out_dir / "codemap.json"
    if not cm_path.is_file():
        raise SystemExit(f"codemap.json not found under {out_dir}; run analyze first")
    codemap = _read_json_object(cm_path, "codemap.json")
    overview, narratives = load_narratives(out_dir)
    diff = None
    if scenario in {"s2", "s4"}:
        roots = repo_roots(codemap, repo)
        if not roots:
            raise SystemExit("S2/S4 need a git checkout. analyze did not record a git repo.")
        base = resolve_baseline(roots, baseline, scenario)
        diff = collect_diff(roots, base, current)
    payload = build_payload(codemap, overview, narratives, scenario, feature, diff, slug)
    slug_value = require_slug(str(payload["meta"]["slug"]), "slug")
    map_dir = allocate_map_dir(out_dir, slug_value)
    map_dir.mkdir(parents=True, exist_ok=True)
    dest = map_dir / f"{slug_value}.json"
    dest.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    log = run_build(dest, map_dir, force, slug_value)
    return {
        "scenario": scenario,
        "slug": slug_value,
        "json": str(dest),
        "html": str(map_dir / f"{slug_value}.html"),
        "dir": str(map_dir),
        "log": log,
        "hand": False,
        "diff_files": len((diff or {}).get("files") or {}),
    }
