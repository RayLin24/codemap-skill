"""Core call-graph pruning, feature slicing, call-chain building, and full-stack linking.

Key upgrades over legacy module_map:
1. Import-Scope Gated Call Filtering: removes ghost cross-file calls caused by
   same-name functions (e.g. `run()`, `load()`, `startPolling()`) when no import
   path supports the edge.
2. Java Interface -> Impl bridging & FastAPI Depends(...) call injection.
3. Multi-module Java source-root & package-layer detection (`controller/service/mapper`).
4. Entry-to-Sink directed call trees per API / Page with automatic folding of
   cross-cutting utility noise (`_ok`, `oper_log`, `asRecord`, etc.) and explicit
   DB table & external service Sink tags.
5. Entry-driven reachability coloring so single-page features (`reports.vue`, `billing`)
   and cross-named helpers (`orders` -> `orderClient.ts`) group cleanly.
6. Full-stack URL normalization matching Frontend `call` <-> Backend `api`.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter, defaultdict, deque
from pathlib import Path
from typing import Any

from extractors import CODE_SUFFIX, extract_repo_metadata

GRAPHIFY_SPEC = "graphifyy[sql]==0.9.102"

DEFAULT_EXCLUDES = [
    "tests/**", "test/**", "**/tests/**", "**/test/**", "**/__tests__/**",
    "**/*.spec.*", "**/*.test.*", "**/mock/**", "**/mocks/**",
    "**/vendor/**", "**/migrations/**", "dist/**", "build/**", "target/**",
    "docs/**", "scripts/**", "examples/**", ".codemap/**",
]

SOURCE_ROOT_CANDIDATES = [
    "src", "app", "lib", "server", "backend", "frontend",
    "packages", "apps", "internal", "pkg", "cmd",
]

DEP_RELATIONS = {
    "calls", "imports", "imports_from", "dynamic_import", "inherits",
    "indirect_call", "references", "uses", "re_exports",
}
IMPORT_RELATIONS = {"imports", "imports_from", "dynamic_import", "re_exports"}
CALL_RELATIONS = {"calls", "indirect_call"}
STRUCTURAL_RELATIONS = {"contains", "method", "declares"}

GENERIC_NAMES = {
    "index", "main", "app", "base", "common", "shared", "utils", "util",
    "helpers", "helper", "types", "type", "typing", "models", "model",
    "schemas", "schema", "components", "component", "views", "view",
    "pages", "page", "api", "apis", "routes", "route", "router", "routers",
    "services", "service", "domain", "repositories", "repository", "repo",
    "core", "config", "configs", "settings", "constants", "const", "store",
    "stores", "hooks", "composables", "modules", "module", "layout",
    "layouts", "styles", "assets", "init", "tests", "test", "mock", "client",
    "clients", "server", "tools", "lib", "errors", "exceptions", "enums",
    "dto", "interfaces", "adapters", "ports", "providers", "llm", "prompts",
    "data", "db", "cache", "log", "logging", "logs", "detail", "list",
    "task_list", "task_detail", "dialog", "dialogs", "form", "forms",
    "workers", "worker", "jobs", "tasks", "task", "handlers", "handler",
    "middleware", "middlewares", "plugins", "plugin", "src", "public",
    "static", "templates", "template", "mappers", "mapper", "entity",
    "entities", "controller", "controllers", "dao", "impl", "vo", "po",
    "java", "kotlin", "resources", "com", "cn", "org", "net", "io",
    "v1", "v2", "agent", "system",
}

NAME_SUFFIXES = [
    "_repository", "_repo", "_services", "_service", "_router", "_routes",
    "_route", "_api", "_controller", "_schemas", "_schema", "_models",
    "_model", "_store", "_view", "_page", "_dto", "_dao", "_mapper",
    "_handlers", "_handler", "_impl", "_vo", "_po",
]

# Cross-cutting / noisy helper symbols folded by default in business call trees
NOISE_SYMBOL_RE = re.compile(
    r"^(?:_?ok|_?err|_?error|_?fail|_?resp|_?response|_?repo|_?repository|_?svc|_?service|_?db|_?get_db|"
    r"get_settings|_?operator|_?owner_username|operator_name|operator_username|oper_detail|"
    r"request_is_superadmin|request_role_code|is_superadmin_account|owner_scope|"
    r"asRecord|asBool|asStr|asNum|strOf|numOf|enc|dec|emit|logger|log|info|warn|error|debug|"
    r"require_perm|require_any|get_current_user|record_oper_log|oper_log|"
    r"to_dict|from_dict|model_dump|json_dump|_json_dump|_json_load|_as_datetime|"
    r"getLogger|toString|equals|hashCode|builder|build)$",
    re.I,
)

# Typical ambiguous short/generic function names prone to false positive calls
AMBIGUOUS_FUNC_NAMES = {
    "run", "load", "save", "get", "set", "list", "create", "update", "delete",
    "init", "close", "start", "stop", "submit", "reset", "clear", "open",
    "format", "parse", "validate", "check", "handle", "process", "execute",
    "startPolling", "stopPolling", "download", "export", "search", "fetch",
    "render", "build", "resolve", "normalize", "main", "apply", "call",
}


def run_cmd(cmd: list[str], env: dict[str, str] | None = None) -> str:
    proc = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env
    )
    output = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0:
        sys.stderr.write(output[-4000:])
        raise SystemExit(f"command failed ({proc.returncode}): {' '.join(cmd[:6])} ...")
    return output


def ensure_git_exclude(repo: Path, pattern: str = ".codemap/") -> bool:
    """Safely add pattern to .git/info/exclude without touching .gitignore."""
    git_dir = repo / ".git"
    if git_dir.is_file():
        # git worktree: `.git` file contains `gitdir: <path>`
        try:
            content = git_dir.read_text(encoding="utf-8", errors="replace").strip()
            if content.startswith("gitdir:"):
                git_dir = (repo / content.split(":", 1)[1].strip()).resolve()
        except OSError:
            return False
    if not git_dir.is_dir():
        return False
    info_dir = git_dir / "info"
    info_dir.mkdir(parents=True, exist_ok=True)
    exclude_file = info_dir / "exclude"
    existing = ""
    if exclude_file.exists():
        existing = exclude_file.read_text(encoding="utf-8", errors="replace")
    lines = [ln.strip() for ln in existing.splitlines()]
    if pattern in lines or pattern.rstrip("/") in lines:
        return False
    prefix = "" if (not existing or existing.endswith("\n")) else "\n"
    with exclude_file.open("a", encoding="utf-8") as fh:
        fh.write(f"{prefix}# codemap local artifacts (auto-managed)\n{pattern}\n")
    return True


def build_graphify_ast(repo: Path, graph_root: Path, excludes: list[str], force: bool) -> None:
    """Run local deterministic Tree-sitter AST extraction via uvx graphifyy."""
    uvx = shutil.which("uvx")
    if not uvx:
        raise SystemExit(
            "uvx not found. Install uv first: winget install astral-sh.uv (Windows) "
            "or curl -LsSf https://astral.sh/uv/install.sh | sh"
        )
    env = {**os.environ, "GRAPHIFY_BACKEND": "none", "PYTHONIOENCODING": "utf-8"}
    cmd = [
        uvx, "--from", GRAPHIFY_SPEC, "graphify", "extract",
        str(repo), "--code-only", "--out", str(graph_root),
    ]
    for pattern in excludes:
        cmd += ["--exclude", pattern]
    if force:
        cmd.append("--force")
    log = run_cmd(cmd, env)
    summary = [
        line for line in log.splitlines()
        if "found" in line or ("wrote" in line and "graph.json" in line)
    ]
    if summary:
        print("\n".join(summary[-3:]))
    log2 = run_cmd(
        [uvx, "--from", GRAPHIFY_SPEC, "graphify", "cluster-only", str(graph_root), "--no-label", "--no-viz"],
        env,
    )
    if log2.strip():
        print(log2.strip().splitlines()[-1])


def normalize_name(name: str) -> str:
    stem = CODE_SUFFIX.sub("", name)
    stem = re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", stem).lower()
    stem = re.sub(r"[^a-z0-9]+", "_", stem).strip("_")
    changed = True
    while changed:
        changed = False
        for suffix in NAME_SUFFIXES:
            if stem.endswith(suffix) and len(stem) > len(suffix):
                stem = stem[: -len(suffix)]
                changed = True
    return stem


def is_file_node(node: dict[str, Any]) -> bool:
    label = node.get("label") or ""
    return "/" in label or bool(CODE_SUFFIX.search(label))


def detect_roots(files: list[str]) -> list[str]:
    """Detect source roots, including Maven multi-module `*/src/main/java`."""
    java_roots = sorted(
        {
            m.group(1)
            for f in files
            for m in [re.match(r"^((?:[^/]+/)*src/main/(?:java|kotlin))/", f)]
            if m
        }
    )
    if java_roots:
        return java_roots
    first = Counter(f.split("/")[0] for f in files if "/" in f)
    roots = [c for c in SOURCE_ROOT_CANDIDATES if first.get(c, 0) >= 3]
    return roots or [""]


def _java_strip_base_pkg(rel: str) -> list[str]:
    """Strip common com/company/project prefix for Java package paths to expose real layers."""
    parts = rel.split("/")
    if len(parts) > 4 and parts[0] in ("com", "cn", "org", "net", "io"):
        # Usually com/<org>/<project>/<layer>/...
        return parts[3:]
    return parts


def layer_of(path: str, root: str) -> tuple[str, list[str]]:
    rel = path[len(root) + 1 :] if root else path
    if root.endswith(("src/main/java", "src/main/kotlin")):
        parts = _java_strip_base_pkg(rel)
        module_prefix = root.split("/src/main/")[0] if "/src/main/" in root else ""
        if len(parts) == 1:
            return (module_prefix or "(根目录)"), [normalize_name(parts[0])]
        layer = f"{module_prefix}/{parts[0]}" if module_prefix else parts[0]
        return layer, [normalize_name(p) for p in parts]
    parts = rel.split("/")
    if len(parts) == 1:
        return "(根目录)", [normalize_name(parts[0])]
    return parts[0], [normalize_name(p) for p in parts]


def classify_layer_role(layer_name: str, file_path: str) -> str:
    """Classify a layer or file into canonical architectural swimlane roles."""
    low = (layer_name + " " + file_path).lower()
    if any(k in low for k in ("views/", "pages/", "/views", "/pages", ".vue", ".tsx", ".jsx", "router/", "routes")):
        if "/api/" in low or "api/modules" in low:
            return "fe_api"
        if "/types/" in low or "/stores/" in low or "/composables/" in low or "/utils/" in low:
            return "fe_support"
        return "frontend"
    if any(k in low for k in ("api/modules", "src/api", "/api/client")):
        return "fe_api"
    if any(k in low for k in ("controller", "/routes", "api/v1", "api/routes", "endpoints", "handlers")):
        return "api"
    if any(k in low for k in ("repositories", "repository", "/dao", "/mapper", "kingbase", "mysql", "postgres")):
        return "db"
    if any(k in low for k in ("providers", "clients", "external", "llm", "ocr", "asr", "storage")):
        return "external"
    if any(k in low for k in ("domain", "entities", "entity", "models", "enums", "pricing", "rules", "layout/engine")):
        return "domain"
    if any(k in low for k in ("services", "service", "workflows", "orchestrat")):
        return "service"
    return "core"


def split_modules(files: list[str], base: str, max_files: int) -> list[str]:
    def under(prefix: str) -> list[str]:
        return [f for f in files if not prefix or f.startswith(prefix + "/")]

    def split(prefix: str, depth: int) -> list[str]:
        inside = under(prefix)
        rel_start = len(prefix) + 1 if prefix else 0
        subdirs = sorted({f[rel_start:].split("/")[0] for f in inside if "/" in f[rel_start:]})
        direct = [f for f in inside if "/" not in f[rel_start:]]
        if not subdirs:
            return [prefix]
        if len(subdirs) == 1 and not direct:
            return split(f"{prefix}/{subdirs[0]}" if prefix else subdirs[0], depth)
        if depth > 0 and (len(inside) <= max_files or depth >= 4):
            return [prefix]
        result: list[str] = []
        for sub in subdirs:
            result += split(f"{prefix}/{sub}" if prefix else sub, depth + 1)
        if direct:
            result.append(f"{prefix}/*" if prefix else "*")
        return result

    return split(base, 0)


def module_for(path: str, modules: list[str]) -> str | None:
    best = None
    for m in modules:
        if m.endswith("*"):
            parent = m[:-2] if m != "*" else ""
            if (path.rsplit("/", 1)[0] if "/" in path else "") == parent:
                return m
        elif path.startswith(m + "/") and (best is None or len(m) > len(best)):
            best = m
    return best


def normalize_url_template(url: str, strip_prefixes: tuple[str, ...] = ("/api/v1", "/api/v2", "/api")) -> str:
    """Normalize HTTP URL paths so frontend `${taskId}` and backend `{task_id}` match."""
    u = (url or "").strip()
    if not u:
        return ""
    # Strip query string and protocol/host
    u = u.split("?", 1)[0].split("#", 1)[0]
    u = re.sub(r"^https?://[^/]+", "", u)
    # Normalize template expressions: ${...}, {id}, :id -> /{param}
    u = re.sub(r"\$\{[^}]+\}", "{param}", u)
    u = re.sub(r"\{[^}]+\}", "{param}", u)
    u = re.sub(r"/:([A-Za-z_]\w*)", "/{param}", u)
    # Normalize multiple slashes and trailing slash
    u = re.sub(r"/{2,}", "/", u)
    if not u.startswith("/"):
        u = "/" + u
    for pfx in strip_prefixes:
        if u.startswith(pfx + "/"):
            u = u[len(pfx) :]
            break
    if len(u) > 1 and u.endswith("/"):
        u = u[:-1]
    return u


def git_info(repo: Path) -> dict[str, str]:
    def git(*args: str) -> str:
        try:
            res = subprocess.run(
                ["git", "-C", str(repo), *args],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            return res.stdout.strip() if res.returncode == 0 else ""
        except OSError:
            return ""

    dirty = git("status", "--porcelain")
    return {
        "commit": git("rev-parse", "--short", "HEAD"),
        "full_commit": git("rev-parse", "HEAD"),
        "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
        "dirty_files": str(len(dirty.splitlines())) if dirty else "0",
    }


def git_changed_files_since(repo: Path, prev_commit: str) -> list[str]:
    """Return list of changed files since prev_commit (plus uncommitted changes)."""
    changed: set[str] = set()
    try:
        if prev_commit:
            r1 = subprocess.run(
                ["git", "-C", str(repo), "diff", "--name-only", prev_commit, "HEAD"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            if r1.returncode == 0:
                changed.update(ln.strip().replace("\\", "/") for ln in r1.stdout.splitlines() if ln.strip())
        r2 = subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if r2.returncode == 0:
            for ln in r2.stdout.splitlines():
                if len(ln) > 3:
                    changed.add(ln[3:].strip().replace("\\", "/"))
    except OSError:
        pass
    return sorted(changed)


_FE_NAME_RE = re.compile(r"(?:-web|-frontend|-ui|-admin|^frontend$|^web$)$")
_BE_NAME_RE = re.compile(r"(?:-api|-backend|-server|^api$|^backend$|^server$)$")


def symbol_label(label: str) -> str:
    """Normalize a graph symbol the same way ghost pruning and lookups do."""
    return (label or "").strip().rstrip("()").lstrip(".")


def is_ghost_cross_file_call(
    relation: str,
    source_file: str,
    target_file: str,
    target_label: str,
    confidence: str | None,
    import_reach: dict[str, set[str]],
) -> bool:
    """True when a cross-file call should be dropped (shared by analyze and impact).

    Java/Kotlin files in the same directory may call each other without an import.
    Ambiguous names compare after stripping a leading ``.`` so ``.get`` matches ``get``.
    """
    if relation not in CALL_RELATIONS or not source_file or not target_file or source_file == target_file:
        return False
    label = symbol_label(target_label)
    same_dir = Path(source_file).parent == Path(target_file).parent
    has_import = target_file in import_reach.get(source_file, set())
    same_pkg = source_file.endswith((".java", ".kt")) and target_file.endswith((".java", ".kt")) and same_dir
    if has_import or same_pkg:
        return False
    conf = (confidence or "EXTRACTED").upper()
    if conf == "INFERRED" or label in AMBIGUOUS_FUNC_NAMES or not same_dir:
        return True
    return False


def file_layer_name(root: str, layer: str) -> str:
    """Compose the displayed layer. JVM roots already include the module prefix."""
    if root and not root.endswith(("src/main/java", "src/main/kotlin")) and layer != "(根目录)":
        return f"{root}/{layer}"
    return layer


def iter_framework_call_edges(
    meta: dict[str, Any],
    nodes: dict[str, dict[str, Any]],
    clean_links: list[dict[str, Any]],
    symbol_lookup: dict[tuple[str, str], str],
    import_reach: dict[str, set[str]],
    in_roots_set: set[str],
) -> list[tuple[str, str, str, str, str]]:
    """Synthetic caller→callee edges for Java ``implements`` and FastAPI ``Depends``.

    Each item is ``(caller_id, callee_id, relation, caller_file, callee_file)``.
    """
    java_impl_map: dict[str, list[dict[str, str]]] = meta.get("java_impl_map") or {}
    java_iface_file_to_impls: dict[str, list[str]] = defaultdict(list)
    for src, classes in (meta.get("java_classes_by_file") or {}).items():
        for cls in classes:
            if cls.get("kind") == "interface" and cls.get("name") in java_impl_map:
                for impl in java_impl_map[cls["name"]]:
                    java_iface_file_to_impls[src].append(impl["file"])

    edges: list[tuple[str, str, str, str, str]] = []
    for edge in clean_links:
        rel = edge.get("relation")
        if rel not in CALL_RELATIONS:
            continue
        source = nodes.get(edge["source"])
        target = nodes.get(edge["target"])
        if not source or not target:
            continue
        sf = (source.get("source_file") or "").replace("\\", "/")
        tf = (target.get("source_file") or "").replace("\\", "/")
        if sf not in in_roots_set or tf not in in_roots_set:
            continue
        if tf not in java_iface_file_to_impls:
            continue
        label = symbol_label(target.get("label") or "")
        for impl_file in java_iface_file_to_impls[tf]:
            impl_nid = symbol_lookup.get((impl_file, label))
            if impl_nid and impl_nid != edge["target"]:
                edges.append((edge["target"], impl_nid, "implements_bridge", tf, impl_file))

    for sf, handler, dep_name in meta.get("depends_edges") or []:
        handler_id = symbol_lookup.get((sf, symbol_label(handler)))
        dep_short = symbol_label(dep_name.rsplit(".", 1)[-1])
        if not handler_id:
            continue
        for cand_file in [sf, *import_reach.get(sf, set())]:
            dep_id = symbol_lookup.get((cand_file, dep_short))
            if dep_id and dep_id != handler_id:
                edges.append((handler_id, dep_id, "depends", sf, cand_file))
                break
    return edges


def _sorted_child_dirs(parent: Path) -> list[Path]:
    try:
        kids = list(parent.iterdir())
    except OSError:
        return []
    dirs = [d for d in kids if d.is_dir() and not d.name.startswith(".")]
    dirs.sort(key=lambda d: d.name.lower())
    return dirs


def _is_backend_named(path: Path) -> bool:
    return bool(_BE_NAME_RE.search(path.name.lower()))


def _is_frontend_named(path: Path) -> bool:
    return bool(_FE_NAME_RE.search(path.name.lower()))


def _has_backend_manifest(path: Path) -> bool:
    return (path / "pyproject.toml").exists() or (path / "pom.xml").exists() or (path / "go.mod").exists()


def _could_be_frontend(path: Path) -> bool:
    if not (path / "package.json").exists():
        return False
    if _has_backend_manifest(path):
        return False
    if _is_backend_named(path) and not _is_frontend_named(path):
        return False
    return True


def _could_be_backend(path: Path) -> bool:
    if _has_backend_manifest(path):
        return True
    return _is_backend_named(path) and not _is_frontend_named(path)


def _shares_stem(name: str, stem: str) -> bool:
    if not stem:
        return False
    return name == stem or name.startswith(stem + "-") or name.startswith(stem + "_")


def _pick_counterpart(
    siblings: list[Path],
    stem: str,
    accept: Any,
    name_re: re.Pattern[str],
) -> Path | None:
    """Prefer a same-stem sibling. A generic name match is used only when unique."""
    ranked: list[tuple[int, str, Path]] = []
    for sib in siblings:
        if not accept(sib):
            continue
        sn = sib.name.lower()
        named = bool(name_re.search(sn))
        same = _shares_stem(sn, stem)
        if same and named:
            ranked.append((0, sn, sib))
        elif same:
            ranked.append((1, sn, sib))
        elif named:
            ranked.append((2, sn, sib))
    if not ranked:
        return None
    best = min(rank for rank, _sn, _sib in ranked)
    top = [sib for rank, _sn, sib in ranked if rank == best]
    if best == 2 and len(top) != 1:
        return None
    top.sort(key=lambda p: p.name.lower())
    return top[0]


def _pair_named_trees(frontends: list[Path], backends: list[Path]) -> tuple[Path, Path] | None:
    matches: list[tuple[Path, Path]] = []
    for fe in frontends:
        fe_stem = re.sub(r"(-web|-frontend|-ui|-admin)$", "", fe.name.lower())
        for be in backends:
            be_stem = re.sub(r"(-api|-backend|-server)$", "", be.name.lower())
            if fe_stem and fe_stem == be_stem:
                matches.append((fe, be))
    if matches:
        matches.sort(key=lambda pair: (pair[0].name.lower(), pair[1].name.lower()))
        fe, be = matches[0]
        return fe.resolve(), be.resolve()
    if len(frontends) == 1 and len(backends) == 1:
        return frontends[0].resolve(), backends[0].resolve()
    return None


def _repo_role_for_pairing(repo: Path) -> str:
    """Classify a repo as frontend or backend for sibling pairing.

    A Node backend (``package.json`` plus an ``-api``/``-server``/``-backend``
    name) is not also a frontend, which used to make both flags true and skip
    pairing entirely.
    """
    name_be = _is_backend_named(repo)
    name_fe = _is_frontend_named(repo)
    is_be = (
        (repo / "pyproject.toml").exists()
        or (repo / "pom.xml").exists()
        or (repo / "requirements.txt").exists()
        or (repo / "go.mod").exists()
        or name_be
    )
    is_fe = (repo / "package.json").exists() and not (repo / "pyproject.toml").exists() and not (repo / "pom.xml").exists()
    if is_be and is_fe:
        if name_be and not name_fe:
            is_fe = False
        elif name_fe and not name_be:
            is_be = False
        else:
            return ""
    if is_be and not is_fe:
        return "backend"
    if is_fe and not is_be:
        return "frontend"
    return ""


def detect_sibling_pair(repo: Path) -> tuple[Path | None, Path | None]:
    """Auto-detect paired (frontend_repo, backend_repo) in the same workspace or parent dir."""
    # Case 1: repo itself is a parent workspace containing paired subdirs.
    # Directory order is sorted so the pair does not depend on filesystem readdir.
    subdirs = _sorted_child_dirs(repo)
    frontends = [d for d in subdirs if _could_be_frontend(d) and _is_frontend_named(d)]
    backends = [d for d in subdirs if _could_be_backend(d)]
    paired = _pair_named_trees(frontends, backends)
    if paired:
        return paired

    # Case 2: repo sits beside its sibling. Same-stem wins over an unrelated
    # ``-web`` / ``-api`` directory when several candidates match.
    parent = repo.parent
    if not parent.is_dir():
        return None, None
    siblings = [d for d in _sorted_child_dirs(parent) if d.resolve() != repo.resolve()]
    role = _repo_role_for_pairing(repo)
    name = repo.name.lower()
    if role == "backend":
        stem = re.sub(r"(-api|-backend|-server)$", "", name)
        sib = _pick_counterpart(siblings, stem, _could_be_frontend, _FE_NAME_RE)
        if sib:
            return sib.resolve(), repo.resolve()
    elif role == "frontend":
        stem = re.sub(r"(-web|-frontend|-ui|-admin)$", "", name)
        sib = _pick_counterpart(siblings, stem, _could_be_backend, _BE_NAME_RE)
        if sib:
            return repo.resolve(), sib.resolve()
    return None, None


def _build_import_reachability(
    nodes: dict[str, dict[str, Any]],
    links: list[dict[str, Any]],
) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Build direct file-to-file import graph and 2-hop re-export reachability."""
    direct_imports: dict[str, set[str]] = defaultdict(set)
    re_exports: dict[str, set[str]] = defaultdict(set)
    for e in links:
        rel = e.get("relation")
        if rel not in IMPORT_RELATIONS:
            continue
        s, t = nodes.get(e["source"]), nodes.get(e["target"])
        if not s or not t:
            continue
        sf = (s.get("source_file") or "").replace("\\", "/")
        tf = (t.get("source_file") or "").replace("\\", "/")
        if sf and tf and sf != tf:
            direct_imports[sf].add(tf)
            if rel == "re_exports":
                re_exports[sf].add(tf)
            # Python __init__.py or TS index.ts often re-export submodules via imports_from
            if Path(sf).name in ("__init__.py", "index.ts", "index.js"):
                re_exports[sf].add(tf)

    # Expand 2-hop through re-export barrels (e.g. routes -> services/__init__.py -> services/foo.py)
    reachable: dict[str, set[str]] = defaultdict(set)
    for sf, targets in direct_imports.items():
        reach = set(targets)
        frontier = list(targets)
        for _ in range(2):
            nxt: list[str] = []
            for mid in frontier:
                for sub in re_exports.get(mid, ()):
                    if sub not in reach:
                        reach.add(sub)
                        nxt.append(sub)
            frontier = nxt
        reachable[sf] = reach
    return direct_imports, reachable


def analyze_single_repo(
    repo: Path,
    graph_dir: Path,
    *,
    max_files: int = 40,
    excludes: list[str],
    repo_role: str = "auto",
) -> dict[str, Any]:
    """Aggregate pruned graph, call trees, features, DB tables, and layers for one repo."""
    graph_path = graph_dir / "graph.json"
    graph = json.loads(graph_path.read_text(encoding="utf-8"))
    nodes: dict[str, dict[str, Any]] = {n["id"]: n for n in graph["nodes"]}
    raw_links: list[dict[str, Any]] = graph["links"]

    files = sorted(
        {
            n["source_file"].replace("\\", "/")
            for n in nodes.values()
            if n.get("source_file") and CODE_SUFFIX.search(n["source_file"])
        }
    )
    roots = detect_roots(files)
    in_roots = [f for f in files if any(not r or f.startswith(r + "/") for r in roots)]
    in_roots_set = set(in_roots)
    modules = [m for r in roots for m in split_modules(in_roots, r, max_files)]

    # Deep framework metadata extraction
    meta = extract_repo_metadata(repo, in_roots, roots, excludes)
    entries_by_file: dict[str, list[dict[str, Any]]] = meta["entries"]
    file_tables: dict[str, dict[str, list[str]]] = meta["file_tables"]
    file_externals: dict[str, list[str]] = meta["file_externals"]
    file_statuses: dict[str, list[str]] = meta["file_statuses"]

    # Determine repo role if auto
    has_pages = any(e["kind"] == "page" for es in entries_by_file.values() for e in es)
    has_apis = any(e["kind"] == "api" for es in entries_by_file.values() for e in es)
    if repo_role == "auto":
        if has_pages and not has_apis:
            repo_role = "frontend"
        elif has_apis and not has_pages:
            repo_role = "backend"
        elif has_pages and has_apis:
            repo_role = "fullstack"
        else:
            repo_role = "library"

    # Build import reachability for Ghost-Edge Pruning
    direct_imports, import_reach = _build_import_reachability(nodes, raw_links)

    # Index symbols by (file, label) and by file
    symbols_by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
    symbol_lookup: dict[tuple[str, str], str] = {}
    symbols_by_label: dict[str, list[str]] = defaultdict(list)
    for nid, n in nodes.items():
        sf = (n.get("source_file") or "").replace("\\", "/")
        if sf not in in_roots_set or is_file_node(n) or n.get("file_type") == "concept":
            continue
        lbl = symbol_label(n.get("label") or "")
        symbols_by_file[sf].append(n)
        symbol_lookup[(sf, lbl)] = nid
        symbols_by_label[lbl].append(nid)

    # Prune ghost edges!
    clean_links: list[dict[str, Any]] = []
    pruned_ghost_count = 0
    for e in raw_links:
        rel = e.get("relation")
        if rel in STRUCTURAL_RELATIONS:
            continue
        s, t = nodes.get(e["source"]), nodes.get(e["target"])
        if not s or not t:
            continue
        sf = (s.get("source_file") or "").replace("\\", "/")
        tf = (t.get("source_file") or "").replace("\\", "/")

        if is_ghost_cross_file_call(rel or "", sf, tf, t.get("label") or "", e.get("confidence"), import_reach):
            pruned_ghost_count += 1
            continue
        clean_links.append(e)

    # Build directed call adjacency (symbol -> list of target symbol ids).
    # Java Interface -> Impl and FastAPI Depends edges are added by the same
    # helper query_impact uses, so impact does not drop those links.
    call_adj: dict[str, list[dict[str, Any]]] = defaultdict(list)
    rev_call_adj: dict[str, list[str]] = defaultdict(list)
    file_dep_adj: dict[str, set[str]] = defaultdict(set)

    for e in clean_links:
        rel = e.get("relation")
        s, t = nodes.get(e["source"]), nodes.get(e["target"])
        if not s or not t:
            continue
        sf = (s.get("source_file") or "").replace("\\", "/")
        tf = (t.get("source_file") or "").replace("\\", "/")
        if sf in in_roots_set and tf in in_roots_set and sf != tf and rel in DEP_RELATIONS:
            file_dep_adj[sf].add(tf)
        if rel in CALL_RELATIONS and sf in in_roots_set and tf in in_roots_set:
            call_adj[e["source"]].append({"target": e["target"], "relation": rel, "line": e.get("source_location", "")})
            rev_call_adj[e["target"]].append(e["source"])

    for caller, callee, relation, src_file, dst_file in iter_framework_call_edges(
        meta, nodes, clean_links, symbol_lookup, import_reach, in_roots_set
    ):
        call_adj[caller].append({"target": callee, "relation": relation, "line": ""})
        rev_call_adj[callee].append(caller)
        if relation == "implements_bridge" and src_file and dst_file:
            file_dep_adj[src_file].add(dst_file)

    # Compute layer mapping
    file_layer: dict[str, str] = {}
    for f in in_roots:
        root = next(r for r in roots if not r or f.startswith(r + "/"))
        lyr, _ = layer_of(f, root)
        file_layer[f] = file_layer_name(root, lyr)

    # Feature detection: Combine cross-layer naming + Entry-driven single-page / standalone feature rescue!
    layers_by_name: dict[str, set[str]] = defaultdict(set)
    for f in in_roots:
        root = next(r for r in roots if not r or f.startswith(r + "/"))
        lyr, segs = layer_of(f, root)
        for seg in segs:
            if len(seg) >= 3 and seg not in GENERIC_NAMES and not seg.isdigit():
                layers_by_name[seg].add(f"{root}:{lyr}")

    entry_files = {f for f, es in entries_by_file.items() if any(e["kind"] in ("api", "page") for e in es)}

    # 1) Multi-layer candidate keys
    candidates = {name for name, lyrs in layers_by_name.items() if len(lyrs) >= 2}
    # 2) Rescue entry-bearing standalone features ONLY when not already covered by a multi-layer candidate
    #    (skip pure error/not-found fallback pages)
    RESCUE_SKIP = {"error", "auth_error", "not_found", "forbidden", "403", "404", "500"}
    for ef in entry_files:
        if ef not in in_roots_set:
            continue
        root = next(r for r in roots if not r or ef.startswith(r + "/"))
        _, segs = layer_of(ef, root)
        already_covered = any(
            seg == k or seg.startswith(k + "_")
            for seg in segs for k in candidates
        )
        if already_covered:
            continue
        for seg in reversed(segs):
            if len(seg) >= 3 and seg not in GENERIC_NAMES and seg not in RESCUE_SKIP and not seg.isdigit():
                candidates.add(seg)
                break

    def match_feature_key(path: str, feat_keys: set[str]) -> str | None:
        root = next((r for r in roots if not r or path.startswith(r + "/")), None)
        if root is None:
            return None
        _, segs = layer_of(path, root)
        best = None
        for seg in segs:
            for key in feat_keys:
                if (seg == key or seg.startswith(key + "_")) and (best is None or len(key) > len(best)):
                    best = key
        return best

    first_pass = {f: match_feature_key(f, candidates) for f in in_roots}
    features = {
        k for k in candidates
        if any(v == k and f in entry_files for f, v in first_pass.items())
        and (sum(1 for v in first_pass.values() if v == k) >= 2 or any(v == k and len(entries_by_file.get(f, [])) >= 1 for f, v in first_pass.items()))
    }

    file_feature: dict[str, str | None] = {f: match_feature_key(f, features) for f in in_roots}

    # Entry-driven reachability coloring:
    # If an unattributed non-core/non-util file is EXCLUSIVELY imported by files of a single feature
    # (e.g. `src/api/modules/orderClient.ts` only imported by `orders` views!), assign it to that feature!
    reverse_file_imports: dict[str, set[str]] = defaultdict(set)
    for sf, targets in direct_imports.items():
        for tf in targets:
            reverse_file_imports[tf].add(sf)

    for f in in_roots:
        if file_feature[f] is not None:
            continue
        role = classify_layer_role(file_layer[f], f)
        if role in ("core", "fe_support"):
            continue
        importers = reverse_file_imports.get(f, set())
        imp_feats = {file_feature[imp] for imp in importers if file_feature.get(imp)}
        if len(imp_feats) == 1 and len(importers) >= 1:
            file_feature[f] = next(iter(imp_feats))

    file_module = {f: module_for(f, modules) for f in in_roots}

    # Compute degree & business-weighted symbol score
    degree: Counter[str] = Counter()
    in_degree: Counter[str] = Counter()
    out_degree: Counter[str] = Counter()
    for e in clean_links:
        degree[e["source"]] += 1
        degree[e["target"]] += 1
        out_degree[e["source"]] += 1
        in_degree[e["target"]] += 1

    def symbol_business_score(n: dict[str, Any]) -> float:
        lbl = (n.get("label") or "").strip().rstrip("()").lstrip(".")
        if NOISE_SYMBOL_RE.match(lbl) or lbl.startswith("_"):
            return 0.1 * degree[n["id"]]
        sf = (n.get("source_file") or "").replace("\\", "/")
        role = classify_layer_role(file_layer.get(sf, ""), sf)
        role_boost = {"api": 1.6, "service": 1.8, "domain": 1.5, "frontend": 1.4, "fe_api": 1.3, "db": 1.3}.get(role, 0.8)
        # Prefer orchestrator symbols that BOTH receive calls and make calls
        orchestrator_bonus = 1.4 if (out_degree[n["id"]] >= 2) else 1.0
        return (degree[n["id"]] + 1) * role_boost * orchestrator_bonus

    # Trace Entry-to-Sink Call Tree helper
    def trace_call_tree(start_nid: str, max_depth: int = 5, max_nodes: int = 32) -> dict[str, Any]:
        visited_path: set[str] = set()
        budget = [max_nodes]

        def dfs(nid: str, depth: int, edge_rel: str) -> dict[str, Any]:
            n = nodes[nid]
            sf = (n.get("source_file") or "").replace("\\", "/")
            lbl = (n.get("label") or "").strip().rstrip("()").lstrip(".")
            line_raw = str(n.get("source_location") or "").lstrip("L")
            role = classify_layer_role(file_layer.get(sf, ""), sf)
            is_noise = bool(NOISE_SYMBOL_RE.match(lbl))
            tbls = file_tables.get(sf, {})
            exts = file_externals.get(sf, [])

            node_out: dict[str, Any] = {
                "id": nid,
                "symbol": lbl,
                "file": sf,
                "line": int(line_raw) if line_raw.isdigit() else 0,
                "layer": file_layer.get(sf, ""),
                "role": role,
                "relation": edge_rel,
                "folded": is_noise and depth > 0,
                "tables": tbls if role == "db" or depth > 0 else {},
                "externals": exts if role == "external" else [],
                "children": [],
            }
            if is_noise and depth > 0:
                return node_out
            if depth >= max_depth or budget[0] <= 0:
                return node_out

            visited_path.add(nid)
            # Sort callees: business/service/db/external first, noise last
            callees = call_adj.get(nid, [])
            seen_targets: set[str] = set()
            ranked_callees = []
            for edge in callees:
                tid = edge["target"]
                if tid in seen_targets or tid in visited_path or tid not in nodes:
                    continue
                seen_targets.add(tid)
                tn = nodes[tid]
                tlbl = (tn.get("label") or "").strip().rstrip("()").lstrip(".")
                is_t_noise = bool(NOISE_SYMBOL_RE.match(tlbl))
                ranked_callees.append((1 if is_t_noise else 0, -symbol_business_score(tn), edge))
            ranked_callees.sort(key=lambda x: (x[0], x[1]))

            for _, _, edge in ranked_callees[:8]:
                if budget[0] <= 0:
                    break
                budget[0] -= 1
                node_out["children"].append(dfs(edge["target"], depth + 1, edge["relation"]))
            visited_path.discard(nid)
            return node_out

        return dfs(start_nid, 0, "entry")

    def collect_tree_sinks(tree: dict[str, Any]) -> tuple[dict[str, set[str]], set[str]]:
        tbls: dict[str, set[str]] = defaultdict(set)
        exts: set[str] = set()

        def walk(node: dict[str, Any]) -> None:
            for t, ops in (node.get("tables") or {}).items():
                tbls[t].update(ops)
            for ex in (node.get("externals") or []):
                exts.add(ex)
            for ch in node.get("children") or []:
                walk(ch)

        walk(tree)
        return tbls, exts

    def group_stats(key_of: dict[str, str | None]) -> dict[str, Any]:
        groups: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"files": set(), "symbols": [], "deps": Counter(), "used_by": Counter(), "external": Counter()}
        )
        for n in nodes.values():
            sf = (n.get("source_file") or "").replace("\\", "/")
            key = key_of.get(sf)
            if not key:
                continue
            g = groups[key]
            g["files"].add(sf)
            if not is_file_node(n) and n.get("file_type") != "concept":
                g["symbols"].append(n)
        for e in clean_links:
            if e.get("relation") not in DEP_RELATIONS:
                continue
            s, t = nodes.get(e["source"]), nodes.get(e["target"])
            if not s or not t:
                continue
            ks = key_of.get((s.get("source_file") or "").replace("\\", "/"))
            kt = key_of.get((t.get("source_file") or "").replace("\\", "/"))
            if ks and kt and ks != kt:
                groups[ks]["deps"][kt] += 1
                groups[kt]["used_by"][ks] += 1
            elif ks and not t.get("source_file"):
                label = t.get("label") or ""
                if label and "/" not in label and not label.startswith(("src_", "app_")):
                    groups[ks]["external"][label] += 1

        result: dict[str, Any] = {}
        for key, g in groups.items():
            top = sorted(g["symbols"], key=lambda n: -symbol_business_score(n))[:10]
            file_rank: Counter[str] = Counter()
            for n in g["symbols"]:
                file_rank[n["source_file"].replace("\\", "/")] += int(symbol_business_score(n)) + 1
            # Aggregate DB tables, external hints, and status enums across all files in group
            g_tables: dict[str, set[str]] = defaultdict(set)
            g_exts: set[str] = set()
            g_statuses: set[str] = set()
            for f in g["files"]:
                for t, ops in file_tables.get(f, {}).items():
                    g_tables[t].update(ops)
                g_exts.update(file_externals.get(f, []))
                g_statuses.update(file_statuses.get(f, []))

            result[key] = {
                "file_count": len(g["files"]),
                "symbol_count": len(g["symbols"]),
                "core_files": [f for f, _ in file_rank.most_common(8)],
                "top_symbols": [
                    {
                        "name": (n.get("label") or "").strip().rstrip("()"),
                        "file": n.get("source_file"),
                        "line": str(n.get("source_location") or "").lstrip("L"),
                        "degree": degree[n["id"]],
                    }
                    for n in top
                ],
                "depends_on": dict(g["deps"].most_common(10)),
                "used_by": dict(g["used_by"].most_common(10)),
                "external_libs": [k for k, _ in g["external"].most_common(6)],
                "external_services": sorted(g_exts),
                "tables": {t: sorted(ops) for t, ops in sorted(g_tables.items())},
                "statuses": sorted(g_statuses)[:20],
                "files": sorted(g["files"]),
            }
        return result

    feature_stats = group_stats(file_feature)
    for key, stats in feature_stats.items():
        by_layer: dict[str, list[str]] = defaultdict(list)
        for f in stats["files"]:
            by_layer[file_layer[f]].append(f)
        stats["files_by_layer"] = {k: sorted(v) for k, v in sorted(by_layer.items())}
        stats["entries"] = [dict(e, file=f) for f in stats["files"] for e in entries_by_file.get(f, [])]
        stats["name_hints"] = sorted(
            {t for e in stats["entries"] for t in e.get("tags", []) if t}
            | {e["title"] for e in stats["entries"] if e.get("title")}
        )
        stats["menu_groups"] = sorted({e["group_title"] for e in stats["entries"] if e.get("group_title")})

        # Build concrete Entry-to-Sink call chains for this feature!
        call_chains: list[dict[str, Any]] = []
        # Backend API endpoints
        api_entries = [e for e in stats["entries"] if e["kind"] == "api"]
        for ep in api_entries[:25]:
            handler = ep.get("handler") or ""
            ep_file = ep["file"]
            nid = symbol_lookup.get((ep_file, handler)) if handler else None
            tree = trace_call_tree(nid, max_depth=5, max_nodes=28) if nid else None
            chain_tbls, chain_exts = collect_tree_sinks(tree) if tree else ({}, set())
            call_chains.append(
                {
                    "kind": "api",
                    "method": ep.get("method", ""),
                    "path": ep.get("path", ""),
                    "full_path": ep.get("full_path", ep.get("path", "")),
                    "norm_path": normalize_url_template(ep.get("full_path") or ep.get("path", "")),
                    "summary": ep.get("summary", ""),
                    "handler": handler,
                    "file": ep_file,
                    "line": ep.get("line", 0),
                    "tree": tree,
                    "tables": {t: sorted(ops) for t, ops in sorted(chain_tbls.items())},
                    "externals": sorted(chain_exts),
                }
            )

        # Frontend Page entries -> trace top non-noise symbols in page file + its API calls
        page_entries = [e for e in stats["entries"] if e["kind"] == "page"]
        fe_calls_in_feat = [e for e in stats["entries"] if e["kind"] == "call"]
        for pg in page_entries[:12]:
            pg_file = pg["file"]
            # Find calls made directly or via imported API modules from this page
            pg_api_files = [tf for tf in import_reach.get(pg_file, set()) if classify_layer_role(file_layer.get(tf, ""), tf) == "fe_api"]
            linked_calls = [
                {
                    "method": c.get("method", ""),
                    "path": c.get("path", ""),
                    "norm_path": normalize_url_template(c.get("path", "")),
                    "handler": c.get("handler", ""),
                    "file": c["file"],
                    "line": c.get("line", 0),
                }
                for c in fe_calls_in_feat
                if c["file"] == pg_file or c["file"] in pg_api_files
            ]
            # Pick top 3 orchestrator symbols in page file to build mini trees
            pg_syms = sorted(symbols_by_file.get(pg_file, []), key=lambda n: -symbol_business_score(n))[:3]
            pg_trees = [trace_call_tree(n["id"], max_depth=3, max_nodes=14) for n in pg_syms]
            call_chains.append(
                {
                    "kind": "page",
                    "path": pg.get("path", ""),
                    "title": pg.get("title", ""),
                    "group_title": pg.get("group_title", ""),
                    "menu_code": pg.get("menu_code", ""),
                    "file": pg_file,
                    "router": pg.get("router", ""),
                    "api_calls": linked_calls[:20],
                    "trees": pg_trees,
                }
            )
        stats["call_chains"] = call_chains

    module_stats = group_stats(file_module)
    residual_stats = group_stats({f: m for f, m in file_module.items() if not file_feature.get(f)})
    for key, stats in residual_stats.items():
        stats["module_file_count"] = module_stats[key]["file_count"]
        stats["entries"] = [dict(e, file=f) for f in stats["files"] for e in entries_by_file.get(f, [])]

    layer_stats = group_stats(file_layer)

    # Detect architectural smells (circular dependencies, god files > 500 symbols/edges, orphan files)
    smells: list[dict[str, str]] = []
    # 1. Mutual feature dependencies
    seen_pairs: set[tuple[str, str]] = set()
    for fa, sa in feature_stats.items():
        for fb, cnt in sa["depends_on"].items():
            if fb in feature_stats and fa in feature_stats[fb]["depends_on"]:
                pair = tuple(sorted((fa, fb)))
                if pair not in seen_pairs:
                    seen_pairs.add(pair)
                    smells.append(
                        {
                            "kind": "circular_dep",
                            "title": f"业务模块双向依赖：{fa} ↔ {fb}",
                            "detail": f"{fa}→{fb}（{cnt}条），{fb}→{fa}（{feature_stats[fb]['depends_on'][fa]}条）",
                        }
                    )
    # 2. Oversized files (by symbol count)
    big_files = sorted(((len(syms), f) for f, syms in symbols_by_file.items()), reverse=True)[:5]
    for cnt, bf in big_files:
        if cnt >= 60:
            smells.append({"kind": "god_file", "title": f"超大文件：{bf}", "detail": f"单文件包含 {cnt} 个符号，建议关注职责拆分"})

    return {
        "repo": str(repo),
        "repo_name": repo.name,
        "repo_role": repo_role,
        "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "git": git_info(repo),
        "graphify": GRAPHIFY_SPEC,
        "excludes": excludes,
        "source_roots": roots,
        "api_global_prefix": meta["api_global_prefix"],
        "totals": {
            "code_files": len(in_roots),
            "files_outside_roots": len(files) - len(in_roots),
            "nodes": len(nodes),
            "raw_edges": len(raw_links),
            "clean_edges": len(clean_links),
            "pruned_ghost_edges": pruned_ghost_count,
            "layers": len(layer_stats),
            "modules": len(module_stats),
            "features": len(feature_stats),
            "tables": len({t for s in feature_stats.values() for t in s["tables"]}),
        },
        "layers": layer_stats,
        "features": dict(sorted(feature_stats.items(), key=lambda kv: -kv[1]["file_count"])),
        "modules": dict(sorted(module_stats.items())),
        "other_modules": dict(sorted(residual_stats.items())),
        "smells": smells,
        "file_to_feature": file_feature,
        "graph_dir": str(graph_dir),
    }


def link_fullstack_repos(fe_data: dict[str, Any], be_data: dict[str, Any]) -> dict[str, Any]:
    """Match Frontend API calls to Backend API endpoints and build unified full-stack features."""
    # Index backend API endpoints by normalized path & (method, norm_path)
    be_by_method_path: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    be_by_path: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for fkey, fstat in be_data["features"].items():
        for ch in fstat.get("call_chains", []):
            if ch["kind"] != "api":
                continue
            item = {**ch, "be_feature": fkey}
            np = ch["norm_path"]
            be_by_method_path[(ch.get("method", "").upper(), np)].append(item)
            be_by_path[np].append(item)

    # Also index APIs that ended up in backend other_modules
    for mkey, mstat in be_data["other_modules"].items():
        for e in mstat.get("entries", []):
            if e.get("kind") != "api":
                continue
            np = normalize_url_template(e.get("full_path") or e.get("path", ""))
            item = {
                "kind": "api",
                "method": e.get("method", ""),
                "path": e.get("path", ""),
                "full_path": e.get("full_path", e.get("path", "")),
                "norm_path": np,
                "handler": e.get("handler", ""),
                "file": e.get("file", ""),
                "line": e.get("line", 0),
                "be_feature": f"module:{mkey}",
                "tree": None,
                "tables": mstat.get("tables", {}),
                "externals": mstat.get("external_services", []),
            }
            be_by_method_path[(item["method"].upper(), np)].append(item)
            be_by_path[np].append(item)

    matched_links: list[dict[str, Any]] = []
    fe_to_be_feature_votes: dict[str, Counter[str]] = defaultdict(Counter)

    def match_call(fe_feat: str, call_entry: dict[str, Any]) -> None:
        np = normalize_url_template(call_entry.get("path", ""))
        if not np:
            return
        method = (call_entry.get("method") or "").upper()
        if method:
            # Exact method, plus backend ANY. Do not connect DELETE to a leftover GET.
            cands = list(be_by_method_path.get((method, np), []))
            if method != "ANY":
                cands.extend(be_by_method_path.get(("ANY", np), []))
        else:
            cands = list(be_by_path.get(np, []))
        if not cands:
            return
        be_ep = cands[0]
        matched_links.append(
            {
                "fe_feature": fe_feat,
                "fe_file": call_entry.get("file", ""),
                "fe_line": call_entry.get("line", 0),
                "fe_handler": call_entry.get("handler", ""),
                "method": method or be_ep.get("method", ""),
                "fe_url": call_entry.get("path", ""),
                "norm_path": np,
                "be_feature": be_ep["be_feature"],
                "be_path": be_ep.get("full_path") or be_ep.get("path", ""),
                "be_file": be_ep.get("file", ""),
                "be_line": be_ep.get("line", 0),
                "be_handler": be_ep.get("handler", ""),
                "be_tree": be_ep.get("tree"),
                "tables": be_ep.get("tables", {}),
                "externals": be_ep.get("externals", []),
            }
        )
        if not be_ep["be_feature"].startswith("module:"):
            fe_to_be_feature_votes[fe_feat][be_ep["be_feature"]] += 1

    for fkey, fstat in fe_data["features"].items():
        for e in fstat.get("entries", []):
            if e.get("kind") == "call":
                match_call(fkey, e)

    for mkey, mstat in fe_data["other_modules"].items():
        for e in mstat.get("entries", []):
            if e.get("kind") == "call":
                match_call(f"module:{mkey}", e)

    # Deduplicate matched_links by (fe_file, fe_line, be_file, be_line)
    dedup_links: list[dict[str, Any]] = []
    seen_lk: set[tuple[str, int, str, int]] = set()
    for lk in matched_links:
        sig = (lk["fe_file"], lk["fe_line"], lk["be_file"], lk["be_line"])
        if sig not in seen_lk:
            seen_lk.add(sig)
            dedup_links.append(lk)

    # Map unified fullstack features: pair FE feature <-> BE feature by route votes or normalized name
    feature_pairs: dict[str, dict[str, Any]] = {}
    used_be: set[str] = set()

    def canon(k: str) -> str:
        return k.replace("_v2", "2").replace("-", "_")

    be_by_canon = {canon(k): k for k in be_data["features"]}

    for fe_key, fe_stat in fe_data["features"].items():
        be_key = None
        if fe_to_be_feature_votes.get(fe_key):
            be_key = fe_to_be_feature_votes[fe_key].most_common(1)[0][0]
        elif canon(fe_key) in be_by_canon:
            be_key = be_by_canon[canon(fe_key)]
        if be_key:
            used_be.add(be_key)

        be_stat = be_data["features"].get(be_key) if be_key else None
        unified_key = be_key or fe_key
        if unified_key in feature_pairs:
            # A second frontend sharing this backend used `{key}_fe`. Further
            # collisions need a new suffix or the previous feature is overwritten.
            n = 1
            while True:
                candidate = f"{be_key or fe_key}_fe" if n == 1 else f"{be_key or fe_key}_fe{n}"
                if candidate not in feature_pairs:
                    unified_key = candidate
                    break
                n += 1

        links_here = [
            lk for lk in dedup_links
            if lk["fe_feature"] == fe_key or (be_key and lk["be_feature"] == be_key)
        ]
        # Merge tables, externals, statuses, hints
        merged_tables: dict[str, set[str]] = defaultdict(set)
        if be_stat:
            for t, ops in be_stat.get("tables", {}).items():
                merged_tables[t].update(ops)
        for lk in links_here:
            for t, ops in (lk.get("tables") or {}).items():
                merged_tables[t].update(ops)

        feature_pairs[unified_key] = {
            "key": unified_key,
            "fe_key": fe_key,
            "be_key": be_key,
            "name_hints": sorted(set(fe_stat.get("name_hints", [])) | set(be_stat.get("name_hints", []) if be_stat else [])),
            "menu_groups": fe_stat.get("menu_groups", []),
            "fe_pages": [c for c in fe_stat.get("call_chains", []) if c["kind"] == "page"],
            "be_apis": [c for c in (be_stat.get("call_chains", []) if be_stat else []) if c["kind"] == "api"],
            "fullstack_links": links_here,
            "fe_files": fe_stat.get("files", []),
            "be_files": be_stat.get("files", []) if be_stat else [],
            "tables": {t: sorted(ops) for t, ops in sorted(merged_tables.items())},
            "external_services": sorted(set(be_stat.get("external_services", []) if be_stat else [])),
            "statuses": sorted(set(fe_stat.get("statuses", [])) | set(be_stat.get("statuses", []) if be_stat else [])),
            "depends_on": be_stat.get("depends_on", {}) if be_stat else fe_stat.get("depends_on", {}),
            "used_by": be_stat.get("used_by", {}) if be_stat else fe_stat.get("used_by", {}),
        }

    # Add backend-only features (no matched FE feature yet)
    for be_key, be_stat in be_data["features"].items():
        if be_key in used_be:
            continue
        links_here = [lk for lk in dedup_links if lk["be_feature"] == be_key]
        feature_pairs[be_key] = {
            "key": be_key,
            "fe_key": None,
            "be_key": be_key,
            "name_hints": be_stat.get("name_hints", []),
            "menu_groups": [],
            "fe_pages": [],
            "be_apis": [c for c in be_stat.get("call_chains", []) if c["kind"] == "api"],
            "fullstack_links": links_here,
            "fe_files": sorted({lk["fe_file"] for lk in links_here if lk["fe_file"]}),
            "be_files": be_stat.get("files", []),
            "tables": be_stat.get("tables", {}),
            "external_services": be_stat.get("external_services", []),
            "statuses": be_stat.get("statuses", []),
            "depends_on": be_stat.get("depends_on", {}),
            "used_by": be_stat.get("used_by", {}),
        }

    return {
        "mode": "fullstack",
        "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "frontend": fe_data,
        "backend": be_data,
        "matched_route_count": len(dedup_links),
        "matched_links": dedup_links,
        "unified_features": dict(
            sorted(
                feature_pairs.items(),
                key=lambda kv: -(len(kv[1]["be_files"]) + len(kv[1]["fe_files"])),
            )
        ),
    }


def _repo_block_for_graph(graph_dir: Path, codemap_data: dict[str, Any]) -> dict[str, Any] | None:
    """Return the analyze payload whose graph_dir is the one impact is reading."""
    try:
        target = str(Path(graph_dir).resolve())
    except OSError:
        target = str(graph_dir)
    if codemap_data.get("mode") == "fullstack":
        blocks = [codemap_data.get("backend") or {}, codemap_data.get("frontend") or {}]
    else:
        blocks = [codemap_data]
    for block in blocks:
        raw = block.get("graph_dir")
        if not raw:
            continue
        try:
            if str(Path(raw).resolve()) == target:
                return block
        except OSError:
            if str(raw) == str(graph_dir):
                return block
    return None


def query_impact(graph_dir: Path, symbol_query: str, codemap_data: dict[str, Any], depth: int = 4) -> dict[str, Any]:
    """Reverse-trace who calls symbol_query up to top-level APIs and Frontend Pages."""
    graph = json.loads((graph_dir / "graph.json").read_text(encoding="utf-8"))
    nodes = {n["id"]: n for n in graph["nodes"]}
    links = graph["links"]
    _, import_reach = _build_import_reachability(nodes, links)

    # Match seed nodes
    q_low = symbol_query.lower()
    seeds: list[str] = []
    for nid, n in nodes.items():
        lbl = symbol_label(n.get("label") or "")
        sf = (n.get("source_file") or "").replace("\\", "/")
        if "::" in symbol_query:
            fpart, spart = symbol_query.split("::", 1)
            if fpart.lower() in sf.lower() and spart.lower() == lbl.lower():
                seeds.append(nid)
        elif lbl.lower() == q_low or sf.lower().endswith(q_low):
            seeds.append(nid)

    # Reverse adjacency uses the same ghost-edge rules as analyze_single_repo,
    # then adds Java implements_bridge and FastAPI Depends edges.
    rev: dict[str, list[tuple[str, str]]] = defaultdict(list)
    clean_calls: list[dict[str, Any]] = []
    for e in links:
        rel = e.get("relation")
        if rel not in DEP_RELATIONS:
            continue
        s, t = nodes.get(e["source"]), nodes.get(e["target"])
        if not s or not t:
            continue
        sf = (s.get("source_file") or "").replace("\\", "/")
        tf = (t.get("source_file") or "").replace("\\", "/")
        if is_ghost_cross_file_call(rel or "", sf, tf, t.get("label") or "", e.get("confidence"), import_reach):
            continue
        rev[e["target"]].append((e["source"], rel))
        if rel in CALL_RELATIONS:
            clean_calls.append(e)

    repo_block = _repo_block_for_graph(graph_dir, codemap_data)
    repo = Path(repo_block["repo"]) if repo_block and repo_block.get("repo") else None
    if repo is not None and repo.is_dir():
        code_files = sorted(
            {
                (n.get("source_file") or "").replace("\\", "/")
                for n in nodes.values()
                if n.get("source_file") and CODE_SUFFIX.search(n.get("source_file") or "")
            }
        )
        roots = detect_roots(code_files)
        in_roots = [f for f in code_files if any(not r or f.startswith(r + "/") for r in roots)]
        in_roots_set = set(in_roots)
        symbol_lookup: dict[tuple[str, str], str] = {}
        for nid, n in nodes.items():
            sf = (n.get("source_file") or "").replace("\\", "/")
            if sf not in in_roots_set or is_file_node(n) or n.get("file_type") == "concept":
                continue
            symbol_lookup[(sf, symbol_label(n.get("label") or ""))] = nid
        try:
            impact_meta = extract_repo_metadata(repo, in_roots, roots, list(repo_block.get("excludes") or []))
        except OSError:
            impact_meta = None
        if impact_meta:
            for caller, callee, relation, _src, _dst in iter_framework_call_edges(
                impact_meta, nodes, clean_calls, symbol_lookup, import_reach, in_roots_set
            ):
                rev[callee].append((caller, relation))

    visited: dict[str, int] = {}
    q = deque((sid, 0) for sid in seeds)
    for sid in seeds:
        visited[sid] = 0
    impacted_files: set[str] = set()
    impacted_symbols: list[dict[str, Any]] = []

    while q:
        cur, d = q.popleft()
        if d >= depth:
            continue
        for nxt, rel in rev.get(cur, []):
            if nxt in visited:
                continue
            visited[nxt] = d + 1
            nn = nodes[nxt]
            sf = (nn.get("source_file") or "").replace("\\", "/")
            if sf:
                impacted_files.add(sf)
                impacted_symbols.append(
                    {
                        "depth": d + 1,
                        "relation": rel,
                        "symbol": symbol_label(nn.get("label") or ""),
                        "file": sf,
                        "line": str(nn.get("source_location") or "").lstrip("L"),
                    }
                )
            q.append((nxt, d + 1))

    # Map impacted files & exact handlers -> features, backend APIs, and matched frontend pages
    impacted_features: set[str] = set()
    impacted_apis: list[dict[str, Any]] = []
    impacted_pages: list[dict[str, Any]] = []
    impacted_handlers_by_file: dict[str, set[str]] = defaultdict(set)
    handler_relations = CALL_RELATIONS | {"depends", "implements_bridge"}
    for sy in impacted_symbols:
        if sy["relation"] in handler_relations and sy["file"] and sy["symbol"]:
            impacted_handlers_by_file[sy["file"]].add(sy["symbol"])
    for sid in seeds:
        sn = nodes[sid]
        ssf = (sn.get("source_file") or "").replace("\\", "/")
        slbl = symbol_label(sn.get("label") or "")
        # The seed file is depth 0. Without it, impact on a handler reports
        # no feature and no API, because nothing else pulled that file in.
        if ssf:
            impacted_files.add(ssf)
        if ssf and slbl:
            impacted_handlers_by_file[ssf].add(slbl)

    def check_repo_data(rdata: dict[str, Any]) -> None:
        f2f = rdata.get("file_to_feature", {})
        for f in impacted_files:
            if f2f.get(f):
                impacted_features.add(f2f[f])
        for fkey, fstat in rdata.get("features", {}).items():
            for ch in fstat.get("call_chains", []):
                if ch["kind"] == "api" and ch["file"] in impacted_files:
                    exact_handlers = impacted_handlers_by_file.get(ch["file"])
                    if exact_handlers and ch.get("handler") and ch["handler"] not in exact_handlers:
                        continue
                    impacted_apis.append({"feature": fkey, "method": ch["method"], "path": ch["full_path"], "handler": ch.get("handler", ""), "file": ch["file"], "line": ch["line"]})
                elif ch["kind"] == "page" and ch["file"] in impacted_files:
                    impacted_pages.append({"feature": fkey, "path": ch["path"], "title": ch["title"], "file": ch["file"]})

    if codemap_data.get("mode") == "fullstack":
        check_repo_data(codemap_data["backend"])
        check_repo_data(codemap_data["frontend"])
        api_paths = {normalize_url_template(a["path"]) for a in impacted_apis}
        for lk in codemap_data.get("matched_links", []):
            if lk["norm_path"] in api_paths:
                impacted_pages.append(
                    {
                        "feature": lk["fe_feature"],
                        "path": lk["fe_url"],
                        "title": f"经接口 {lk['method']} {lk['be_path']} 触发",
                        "file": lk["fe_file"],
                    }
                )
    else:
        check_repo_data(codemap_data)

    return {
        "query": symbol_query,
        "seed_count": len(seeds),
        "seeds": [
            {
                "symbol": (nodes[s].get("label") or "").strip().rstrip("()"),
                "file": (nodes[s].get("source_file") or "").replace("\\", "/"),
                "line": str(nodes[s].get("source_location") or "").lstrip("L"),
            }
            for s in seeds[:10]
        ],
        "impacted_features": sorted(impacted_features),
        "impacted_apis": impacted_apis[:30],
        "impacted_pages": impacted_pages[:20],
        "impacted_symbols": sorted(impacted_symbols, key=lambda x: (x["depth"], x["file"]))[:60],
    }
