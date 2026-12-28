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
from collections.abc import Mapping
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
    "Controllers", "Services", "Repositories", "Models", "routes", "config",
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
    "v1", "v2", "agent", "system", "http", "graphql", "resolvers", "resolver",
}

NAME_SUFFIXES = [
    "_repository", "_repo", "_services", "_service", "_router", "_routes",
    "_route", "_api", "_controller", "_schemas", "_schema", "_models",
    "_model", "_store", "_view", "_page", "_dto", "_dao", "_mapper",
    "_handlers", "_handler", "_impl", "_vo", "_po", "_module", "_guard",
    "_pipe", "_resolver", "_hook", "_composable", "_middleware", "_client",
    "_provider", "_worker", "_job", "_task", "_consumer", "_listener",
    "_graphql", "_gql", "_viewset", "_serializer", "_usecase",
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


def _ast_timeout_seconds() -> int | None:
    raw = (os.environ.get("CODEMAP_AST_TIMEOUT") or "").strip()
    if not raw:
        return 300
    try:
        val = int(raw)
        return val if val > 0 else None
    except ValueError:
        return 300


def run_cmd(cmd: list[str], env: dict[str, str] | None = None, *, timeout: int | None = None) -> str:
    eff_timeout = _ast_timeout_seconds() if timeout is None else timeout
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=eff_timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise SystemExit(
            f"command timed out after {eff_timeout}s: {' '.join(cmd[:6])} ... "
            "Set CODEMAP_AST_TIMEOUT=<seconds> to override."
        ) from exc
    output = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0:
        sys.stderr.write(output[-4000:])
        raise SystemExit(f"command failed ({proc.returncode}): {' '.join(cmd[:6])} ...")
    return output


def ensure_git_exclude(repo: Path, pattern: str = ".codemap/") -> bool:
    """Safely add pattern to .git/info/exclude without touching .gitignore."""
    git_dir = repo / ".git"
    entry_pattern = pattern
    if git_dir.is_file():
        # git worktree: `.git` file contains `gitdir: <path>`
        try:
            content = git_dir.read_text(encoding="utf-8", errors="replace").strip()
            if content.startswith("gitdir:"):
                git_dir = (repo / content.split(":", 1)[1].strip()).resolve()
        except OSError:
            return False
    elif not git_dir.is_dir():
        # Monorepo subdirectory: resolve enclosing git repository's gitdir and relative prefix.
        try:
            top_res = _git(repo, "rev-parse", "--show-toplevel")
            gd_res = _git(repo, "rev-parse", "--git-common-dir")
        except OSError:
            return False
        if top_res.returncode != 0 or gd_res.returncode != 0:
            return False
        top_str = top_res.stdout.strip()
        gd_str = gd_res.stdout.strip()
        if not top_str or not gd_str:
            return False
        gd_path = Path(gd_str)
        git_dir = gd_path if gd_path.is_absolute() else (repo / gd_path).resolve()
        top_path = Path(top_str).resolve()
        resolved_repo = repo.resolve()
        if resolved_repo != top_path:
            try:
                rel_prefix = resolved_repo.relative_to(top_path).as_posix().strip("/")
            except ValueError:
                rel_prefix = ""
        else:
            rel_prefix = ""
        if rel_prefix and rel_prefix != "." and not pattern.startswith("/"):
            entry_pattern = f"/{rel_prefix}/{pattern}"
    if not git_dir.is_dir():
        return False
    info_dir = git_dir / "info"
    exclude_file = info_dir / "exclude"
    try:
        info_dir.mkdir(parents=True, exist_ok=True)
        existing = ""
        if exclude_file.exists():
            existing = exclude_file.read_text(encoding="utf-8", errors="replace")
        lines = [ln.strip() for ln in existing.splitlines()]
        if entry_pattern in lines or entry_pattern.rstrip("/") in lines or pattern in lines or pattern.rstrip("/") in lines:
            return False
        prefix = "" if (not existing or existing.endswith("\n")) else "\n"
        with exclude_file.open("a", encoding="utf-8") as fh:
            fh.write(f"{prefix}# codemap local artifacts (auto-managed)\n{entry_pattern}\n")
    except OSError:
        return False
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
    fp = file_path.replace("\\", "/").lower()
    low = (layer_name + " " + fp).lower()
    # Next.js App/Pages API routes are backend API handlers even when under pages/api/
    if re.search(r"(?:^|/)(?:app|pages)/api/", fp):
        return "api"
    if fp.endswith((".graphql", ".gql")):
        return "api"
    if any(k in fp for k in (".controller.", ".resolver.", "_controller.rb", "controller.php", "controller.cs")):
        return "api"
    if any(k in fp for k in (".repository.", ".dao.", ".mapper.", "repository.cs", "repository.php", "repository.rs")):
        return "db"
    if any(k in fp for k in (".service.", "service.cs", "service.php", "service.rs")):
        return "service"
    if any(k in fp for k in (".entity.", ".model.", ".prisma")):
        return "domain"
    if any(k in fp for k in ("/jobs/", "/workers/", "/tasks/", "_job.rb", "_worker.py", "worker.ts", "consumer.py")):
        return "service"
    if any(k in low for k in ("views/", "pages/", "/views", "/pages", ".vue", ".tsx", ".jsx", ".svelte", "router/", "routes")):
        if fp.endswith((".rs", ".rb", ".php", ".cs", ".go", ".py", ".java", ".kt")):
            return "api"
        if "/api/" in low or "api/modules" in low:
            return "fe_api"
        if "/types/" in low or "/stores/" in low or "/composables/" in low or "/hooks/" in low or "/utils/" in low:
            return "fe_support"
        return "frontend"
    if any(k in low for k in ("api/modules", "src/api", "/api/client")):
        return "fe_api"
    if any(k in low for k in ("controller", "/routes", "api/v1", "api/routes", "endpoints", "handlers", "internal/handler", "cmd/", "graphql", "resolvers")):
        return "api"
    if any(k in low for k in ("repositories", "repository", "/dao", "/mapper", "/repo/", "internal/repo", "kingbase", "mysql", "postgres", "migrations", "db/")):
        return "db"
    if any(k in low for k in ("providers", "clients", "external", "llm", "ocr", "asr", "storage")):
        return "external"
    if any(k in low for k in ("domain", "entities", "entity", "models", "enums", "pricing", "rules", "layout/engine")):
        return "domain"
    if any(k in low for k in ("services", "service", "workflows", "orchestrat", "usecase")):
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


def normalize_url_template(
    url: str,
    strip_prefixes: tuple[str, ...] = ("/api/v1", "/api/v2", "/api/v3", "/api"),
) -> str:
    """Normalize HTTP URL paths so frontend `${taskId}` and backend `{task_id}` match."""
    u = (url or "").strip()
    if not u:
        return ""
    # Strip query string and protocol/host
    u = u.split("?", 1)[0].split("#", 1)[0]
    u = re.sub(r"^https?://[^/]+", "", u)
    # Normalize template expressions: ${...}, {id}, {id:int}, <int:id>, [id], [...slug], :id(\d+), :id, *slug -> {param}
    u = re.sub(r"\$\{[^}]+\}", "{param}", u)
    u = re.sub(r"\{[^}]+\}", "{param}", u)
    u = re.sub(r"<(?:[A-Za-z_]\w*:)?[A-Za-z_]\w*>", "{param}", u)
    u = re.sub(r"\[\[\.\.\.[^\]]+\]\]|\[\.\.\.[^\]]+\]|\[[^\]/]+\]", "{param}", u)
    u = re.sub(r"/:([A-Za-z_]\w*)(?:\([^)]*\))?\??", "/{param}", u)
    u = re.sub(r"/\*([A-Za-z_]\w*)", "/{param}", u)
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


_COMMIT_RE = re.compile(r"^[0-9a-fA-F]{40}$")


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run git with CJK paths left as UTF-8, not octal ``core.quotePath`` escapes."""
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "core.quotepath=false", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def resolve_commit(repo: Path, ref: str) -> str:
    """Resolve ``ref`` to a full SHA.

    Unsafe or unknown refs return ``""``. Callers must not pass the original
    string to ``git diff``: a value such as ``--output=/tmp/file`` is a git
    option, not a revision.
    """
    ref = (ref or "").strip()
    if not ref or ref.startswith("-") or any(ch in ref for ch in "\r\n\x00"):
        return ""
    try:
        proc = _git(repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
    except OSError:
        return ""
    sha = (proc.stdout or "").strip()
    if proc.returncode != 0 or not _COMMIT_RE.fullmatch(sha):
        return ""
    return sha


def _unquote_git_path(path: str) -> str:
    path = path.strip()
    if len(path) >= 2 and path[0] == '"' and path[-1] == '"' and path.count('"') == 2:
        return path[1:-1]
    return path


def _porcelain_path(line: str) -> str:
    """Path from one ``git status --porcelain`` line.

    Renames are ``R  old -> new``. The destination is the path that exists now.
    """
    if len(line) < 4:
        return ""
    path = line[3:].strip()
    if line[0] in {"R", "C"} and " -> " in path:
        path = path.rsplit(" -> ", 1)[-1].strip()
    return _unquote_git_path(path).replace("\\", "/")


def git_info(repo: Path) -> dict[str, str]:
    def git(*args: str) -> str:
        try:
            res = _git(repo, *args)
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
    """Return changed files since prev_commit, plus uncommitted changes.

    ``prev_commit`` is resolved to a commit SHA first. A ref that does not
    resolve contributes no historical diff (working tree status is still
    included) and is never forwarded to ``git diff``.

    Paths are normalized relative to ``repo`` even when ``repo`` is a
    subdirectory of an enclosing monorepo git checkout.
    """
    changed: set[str] = set()
    try:
        rel_prefix = ""
        top_res = _git(repo, "rev-parse", "--show-toplevel")
        if top_res.returncode == 0 and top_res.stdout.strip():
            top = Path(top_res.stdout.strip()).resolve()
            resolved_repo = repo.resolve()
            if resolved_repo != top:
                try:
                    rel_prefix = resolved_repo.relative_to(top).as_posix().strip("/")
                except ValueError:
                    rel_prefix = ""

        def to_repo_rel(raw_path: str) -> str:
            norm = raw_path.strip().replace("\\", "/").lstrip("./")
            if not norm:
                return ""
            if not rel_prefix:
                return norm
            head = rel_prefix + "/"
            return norm[len(head) :] if norm.startswith(head) else ""

        if prev_commit:
            sha = resolve_commit(repo, prev_commit)
            if sha:
                r1 = _git(repo, "diff", "--name-only", sha, "HEAD")
                if r1.returncode == 0:
                    for ln in r1.stdout.splitlines():
                        rel = to_repo_rel(ln)
                        if rel:
                            changed.add(rel)
        r2 = _git(repo, "status", "--porcelain", "--untracked-files=all")
        if r2.returncode == 0:
            for ln in r2.stdout.splitlines():
                path = to_repo_rel(_porcelain_path(ln))
                if path:
                    changed.add(path)
    except OSError:
        pass
    return sorted(changed)


_BACKEND_MARKER_FILES = (
    "pyproject.toml",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "requirements.txt",
    "go.mod",
    "Cargo.toml",
    "manage.py",
    "Gemfile",
    "composer.json",
)


def _has_dotnet_project(d: Path) -> bool:
    try:
        return any(p.suffix.lower() in (".csproj", ".sln") for p in d.iterdir() if p.is_file())
    except OSError:
        return False


def _looks_like_backend_dir(d: Path) -> bool:
    name = d.name.lower()
    if any((d / marker).exists() for marker in _BACKEND_MARKER_FILES) or _has_dotnet_project(d):
        return True
    if re.search(r"(-api|-backend|-server|^api$|^backend$|^server$)", name):
        return True
    pkg = d / "package.json"
    if pkg.is_file():
        try:
            txt = pkg.read_text(encoding="utf-8", errors="replace")
            if any(k in txt for k in ('"@nestjs/core"', '"express"', '"fastify"', '"hono"', '"koa"')):
                return True
        except OSError:
            pass
    return False


def _looks_like_frontend_dir(d: Path) -> bool:
    if not (d / "package.json").exists():
        return False
    if any((d / m).exists() for m in _BACKEND_MARKER_FILES) or _has_dotnet_project(d):
        return False
    return not re.search(r"(-api|-backend|-server|^api$|^backend$|^server$)", d.name.lower())


def _sorted_child_dirs(parent: Path) -> list[Path]:
    try:
        kids = list(parent.iterdir())
    except OSError:
        return []
    dirs = [d for d in kids if d.is_dir() and not d.name.startswith(".")]
    dirs.sort(key=lambda d: d.name.lower())
    return dirs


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


_FE_NAME_RE = re.compile(r"(-web|-frontend|-ui|-admin|^frontend$|^web$)")
_BE_NAME_RE = re.compile(r"(-api|-backend|-server|^api$|^backend$|^server$)")


def detect_sibling_pair(repo: Path) -> tuple[Path | None, Path | None]:
    """Auto-detect paired (frontend_repo, backend_repo) in same workspace, monorepo apps/, or parent dir."""
    name = repo.name.lower()

    def _pair_under(container: Path) -> tuple[Path | None, Path | None]:
        subdirs = _sorted_child_dirs(container)
        frontends = [
            d for d in subdirs
            if _FE_NAME_RE.search(d.name.lower()) and _looks_like_frontend_dir(d)
        ]
        backends = [
            d for d in subdirs
            if _BE_NAME_RE.search(d.name.lower()) and _looks_like_backend_dir(d)
        ]
        paired = _pair_named_trees(frontends, backends)
        if paired:
            return paired
        return None, None

    # Case 1: repo itself is a parent workspace or monorepo (including apps/ or packages/)
    fe_sub, be_sub = _pair_under(repo)
    if fe_sub and be_sub:
        return fe_sub, be_sub
    for mono_dir in ("apps", "packages"):
        sub = repo / mono_dir
        if sub.is_dir():
            fe_sub, be_sub = _pair_under(sub)
            if fe_sub and be_sub:
                return fe_sub, be_sub

    # Case 2: repo is inside a parent directory alongside its sibling.
    # Same-stem wins over an unrelated ``-web`` / ``-api`` directory.
    parent = repo.parent
    if not parent.is_dir():
        return None, None
    siblings = [d for d in _sorted_child_dirs(parent) if d.resolve() != repo.resolve()]

    is_fe = _looks_like_frontend_dir(repo)
    is_be = _looks_like_backend_dir(repo)

    if is_be and not is_fe:
        stem = re.sub(r"(-api|-backend|-server)$", "", name)
        sib = _pick_counterpart(siblings, stem, _looks_like_frontend_dir, _FE_NAME_RE)
        if sib:
            return sib.resolve(), repo.resolve()
    elif is_fe and not is_be:
        stem = re.sub(r"(-web|-frontend|-ui|-admin)$", "", name)
        sib = _pick_counterpart(siblings, stem, _looks_like_backend_dir, _BE_NAME_RE)
        if sib:
            return repo.resolve(), sib.resolve()

    return None, None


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

    Same-directory package calls stay for Java/Kotlin/Go/C#/Rust/PHP. Ambiguous
    names compare after stripping a leading ``.`` so ``.get`` matches ``get``.
    Cross-directory EXTRACTED calls without an import path are pruned.
    """
    if relation not in CALL_RELATIONS or not source_file or not target_file or source_file == target_file:
        return False
    label = symbol_label(target_label)
    same_dir = Path(source_file).parent == Path(target_file).parent
    has_import = target_file in import_reach.get(source_file, set())
    is_same_pkg = _is_same_package_call(source_file, target_file)
    if has_import or is_same_pkg:
        return False
    conf = (confidence or "EXTRACTED").upper()
    if conf == "INFERRED" or label in AMBIGUOUS_FUNC_NAMES or not same_dir:
        return True
    return False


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
            # Python __init__.py or JS/TS/React index barrel files often re-export submodules via imports_from
            if Path(sf).name in ("__init__.py", "index.ts", "index.js", "index.tsx", "index.jsx", "index.mjs"):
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


def _tree_max_depth(tree: dict[str, Any] | None) -> int:
    """Return maximum call depth of a traced Entry-to-Sink tree (root = 0)."""
    if not isinstance(tree, dict):
        return 0
    children = [ch for ch in (tree.get("children") or []) if not ch.get("folded")]
    if not children:
        return 0
    return 1 + max(_tree_max_depth(ch) for ch in children)


def _is_same_package_call(sf: str, tf: str) -> bool:
    """Allow implicit same-directory calls for languages with directory/package scoping."""
    if not sf or not tf or sf == tf or Path(sf).parent != Path(tf).parent:
        return False
    for exts in ((".java", ".kt"), (".go",), (".cs",), (".rs",), (".php",)):
        if sf.endswith(exts) and tf.endswith(exts):
            return True
    return False


def compute_health_score(codemap_data: dict[str, Any]) -> dict[str, Any]:
    """Compute a deterministic 0-100 Architecture Health Score with category breakdown."""
    is_fs = codemap_data.get("mode") == "fullstack"
    if is_fs:
        smells = list((codemap_data.get("backend") or {}).get("smells") or []) + list(
            (codemap_data.get("frontend") or {}).get("smells") or []
        )
        feats = codemap_data.get("unified_features") or {}
    else:
        smells = list(codemap_data.get("smells") or [])
        feats = codemap_data.get("features") or {}

    # 1. Smell penalties (max -45)
    smell_weights = {
        "circular_layer": 12,
        "circular_dep": 8,
        "god_file": 6,
        "god_feature": 6,
        "deep_call_chain": 5,
    }
    smell_penalty = 0
    smell_counts: Counter[str] = Counter()
    for sm in smells:
        k = str(sm.get("kind") or "other")
        smell_counts[k] += 1
        smell_penalty += smell_weights.get(k, 4)
    smell_penalty = min(45, smell_penalty)

    # 2. Coupling penalty: average high-fan-out/fan-in features (max -20)
    high_coupled = 0
    max_depth_seen = 0
    for f in feats.values():
        c = f.get("coupling") or {}
        fan_in = int(c.get("fan_in", len(f.get("used_by") or {})))
        fan_out = int(c.get("fan_out", len(f.get("depends_on") or {})))
        if fan_in + fan_out >= 8:
            high_coupled += 1
        max_depth_seen = max(max_depth_seen, int(c.get("max_call_depth", 0)))
    coupling_penalty = min(20, high_coupled * 5)

    # 3. Call depth penalty (max -15)
    depth_penalty = 0
    if max_depth_seen >= 7:
        depth_penalty = min(15, (max_depth_seen - 5) * 4)

    # 4. Full-stack route alignment penalty (max -20, fullstack mode only)
    link_penalty = 0
    if is_fs:
        matched = int(codemap_data.get("matched_route_count") or 0)
        un_fe = int(codemap_data.get("unmatched_fe_calls_count") or 0)
        total_fe = matched + un_fe
        if total_fe > 0:
            unmatched_ratio = un_fe / total_fe
            link_penalty = min(20, int(round(unmatched_ratio * 20)))

    score = max(0, min(100, 100 - smell_penalty - coupling_penalty - depth_penalty - link_penalty))
    grade = "A" if score >= 85 else ("B" if score >= 70 else ("C" if score >= 55 else "D"))
    notes: list[str] = []
    if smell_counts.get("circular_layer"):
        notes.append(f"存在 {smell_counts['circular_layer']} 处跨层循环依赖")
    if smell_counts.get("circular_dep"):
        notes.append(f"存在 {smell_counts['circular_dep']} 处模块双向依赖")
    if smell_counts.get("god_file"):
        notes.append(f"存在 {smell_counts['god_file']} 个超大单文件（>=60 符号）")
    if smell_counts.get("deep_call_chain"):
        notes.append(f"存在 {smell_counts['deep_call_chain']} 条深调用链（>=6 跳）")
    if not notes:
        notes.append("分层边界与调用深度整体健康")

    return {
        "score": score,
        "grade": grade,
        "breakdown": {
            "smells_deduction": smell_penalty,
            "coupling_deduction": coupling_penalty,
            "depth_deduction": depth_penalty,
            "linking_deduction": link_penalty,
        },
        "max_call_depth": max_depth_seen,
        "notes": notes,
    }


def analyze_single_repo(
    repo: Path,
    graph_dir: Path,
    *,
    max_files: int = 40,
    excludes: list[str],
    repo_role: str = "auto",
    project_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Aggregate pruned graph, call trees, features, DB tables, coupling, health score, and layers for one repo."""
    cfg = project_config or {}
    extra_noise = {str(x).strip().lower() for x in (cfg.get("noise_symbols") or []) if str(x).strip()}
    feature_aliases: dict[str, str] = {
        str(k).strip().lower(): str(v).strip().lower()
        for k, v in (cfg.get("feature_aliases") or {}).items()
        if str(k).strip() and str(v).strip()
    }
    config_menu_groups: dict[str, str] = {
        str(k).strip().lower(): str(v).strip()
        for k, v in (cfg.get("menu_groups") or {}).items()
        if str(k).strip() and str(v).strip()
    }

    def is_noise_sym(lbl: str) -> bool:
        return bool(NOISE_SYMBOL_RE.match(lbl)) or lbl.lower() in extra_noise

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
    meta = extract_repo_metadata(repo, in_roots, roots, excludes=excludes)
    entries_by_file: dict[str, list[dict[str, Any]]] = meta["entries"]
    file_tables: dict[str, dict[str, list[str]]] = meta["file_tables"]
    file_externals: dict[str, list[str]] = meta["file_externals"]
    file_statuses: dict[str, list[str]] = meta["file_statuses"]
    java_impl_map: dict[str, list[dict[str, str]]] = meta["java_impl_map"]

    # Determine repo role if auto
    has_pages = any(e["kind"] == "page" for es in entries_by_file.values() for e in es)
    has_apis = any(e["kind"] in ("api", "graphql", "job") for es in entries_by_file.values() for e in es)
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
        lbl = (n.get("label") or "").strip().rstrip("()").lstrip(".")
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

    # Build directed call adjacency (symbol -> list of target symbol ids) + Java Impl bridging
    call_adj: dict[str, list[dict[str, Any]]] = defaultdict(list)
    rev_call_adj: dict[str, list[str]] = defaultdict(list)
    file_dep_adj: dict[str, set[str]] = defaultdict(set)

    # Pre-map Java interface file -> impl files
    java_iface_file_to_impls: dict[str, list[str]] = defaultdict(list)
    for f, clss in meta["java_classes_by_file"].items():
        for c in clss:
            if c["kind"] == "interface" and c["name"] in java_impl_map:
                for impl in java_impl_map[c["name"]]:
                    java_iface_file_to_impls[f].append(impl["file"])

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
            # Java Interface -> ServiceImpl bridge: if target is a method in an interface file,
            # also link to same-named method in its Impl file!
            if tf in java_iface_file_to_impls:
                t_lbl = (t.get("label") or "").strip().rstrip("()").lstrip(".")
                for impl_file in java_iface_file_to_impls[tf]:
                    impl_nid = symbol_lookup.get((impl_file, t_lbl))
                    if impl_nid and impl_nid != e["target"]:
                        call_adj[e["target"]].append({"target": impl_nid, "relation": "implements_bridge", "line": ""})
                        rev_call_adj[impl_nid].append(e["target"])
                        file_dep_adj[tf].add(impl_file)

    # Add FastAPI Depends(...) links into call_adj
    for sf, handler, dep_name in meta["depends_edges"]:
        h_nid = symbol_lookup.get((sf, handler))
        dep_short = dep_name.rsplit(".", 1)[-1]
        if not h_nid:
            continue
        # Match target in imported files or same file
        for cand_file in [sf] + list(import_reach.get(sf, set())):
            t_nid = symbol_lookup.get((cand_file, dep_short))
            if t_nid and t_nid != h_nid:
                call_adj[h_nid].append({"target": t_nid, "relation": "depends", "line": ""})
                rev_call_adj[t_nid].append(h_nid)
                break

    # Compute layer mapping
    file_layer: dict[str, str] = {}
    for f in in_roots:
        root = next(r for r in roots if not r or f.startswith(r + "/"))
        lyr, _ = layer_of(f, root)
        file_layer[f] = (
            f"{root}/{lyr}"
            if (root and not root.endswith(("src/main/java", "src/main/kotlin")) and lyr != "(根目录)")
            else lyr
        )

    # Feature detection: Combine cross-layer naming + Entry-driven single-page / standalone feature rescue!
    layers_by_name: dict[str, set[str]] = defaultdict(set)
    for f in in_roots:
        root = next(r for r in roots if not r or f.startswith(r + "/"))
        lyr, segs = layer_of(f, root)
        for seg in segs:
            if len(seg) >= 3 and seg not in GENERIC_NAMES and not seg.isdigit():
                layers_by_name[seg].add(f"{root}:{lyr}")

    entry_files = {f for f, es in entries_by_file.items() if any(e["kind"] in ("api", "page", "job", "graphql") for e in es)}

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

    # Apply project config feature_aliases (merge/rename feature keys deterministically)
    if feature_aliases:
        file_feature = {
            f: (feature_aliases.get(fk, fk) if fk else None)
            for f, fk in file_feature.items()
        }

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
        if is_noise_sym(lbl) or lbl.startswith("_"):
            return 0.1 * degree[n["id"]]
        sf = (n.get("source_file") or "").replace("\\", "/")
        role = classify_layer_role(file_layer.get(sf, ""), sf)
        role_boost = {"api": 1.6, "service": 1.8, "domain": 1.5, "frontend": 1.4, "fe_api": 1.3, "db": 1.3}.get(role, 0.8)
        # Prefer orchestrator symbols that BOTH receive calls and make calls
        orchestrator_bonus = 1.4 if (out_degree[n["id"]] >= 2) else 1.0
        return (degree[n["id"]] + 1) * role_boost * orchestrator_bonus

    # Trace Entry-to-Sink Call Tree helper
    def trace_call_tree(start_nid: str, max_depth: int = 7, max_nodes: int = 32) -> dict[str, Any]:
        visited_path: set[str] = set()
        budget = [max_nodes]

        def dfs(nid: str, depth: int, edge_rel: str) -> dict[str, Any]:
            n = nodes[nid]
            sf = (n.get("source_file") or "").replace("\\", "/")
            lbl = (n.get("label") or "").strip().rstrip("()").lstrip(".")
            line_raw = str(n.get("source_location") or "").lstrip("L")
            role = classify_layer_role(file_layer.get(sf, ""), sf)
            is_noise = is_noise_sym(lbl)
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
                is_t_noise = is_noise_sym(tlbl)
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

    def group_stats(key_of: Mapping[str, str | None]) -> dict[str, Any]:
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
                for tbl_name, ops in file_tables.get(f, {}).items():
                    g_tables[tbl_name].update(ops)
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
                "tables": {tbl_name: sorted(ops) for tbl_name, ops in sorted(g_tables.items())},
                "statuses": sorted(g_statuses)[:20],
                "files": sorted(g["files"]),
            }
        return result

    feature_stats = group_stats(file_feature)
    deep_chain_smells: list[dict[str, str]] = []
    for fkey, stats in feature_stats.items():
        by_layer: dict[str, list[str]] = defaultdict(list)
        for f in stats["files"]:
            by_layer[file_layer[f]].append(f)
        stats["files_by_layer"] = {k: sorted(v) for k, v in sorted(by_layer.items())}
        stats["entries"] = [dict(e, file=f) for f in stats["files"] for e in entries_by_file.get(f, [])]
        stats["name_hints"] = sorted(
            {t for e in stats["entries"] for t in e.get("tags", []) if t}
            | {e["title"] for e in stats["entries"] if e.get("title")}
        )
        mg_list = sorted({e["group_title"] for e in stats["entries"] if e.get("group_title")})
        if fkey.lower() in config_menu_groups:
            mg_list = [config_menu_groups[fkey.lower()]]
        stats["menu_groups"] = mg_list

        # Build concrete Entry-to-Sink call chains for this feature!
        call_chains: list[dict[str, Any]] = []
        max_depth_feat = 0

        # Backend API endpoints
        api_entries = [e for e in stats["entries"] if e["kind"] == "api"]
        for ep in api_entries[:25]:
            handler = ep.get("handler") or ""
            ep_file = ep["file"]
            ep_nid = symbol_lookup.get((ep_file, handler)) if handler else None
            tree = trace_call_tree(ep_nid, max_depth=7, max_nodes=28) if ep_nid else None
            cdepth = _tree_max_depth(tree)
            max_depth_feat = max(max_depth_feat, cdepth)
            if cdepth >= 6:
                deep_chain_smells.append(
                    {
                        "kind": "deep_call_chain",
                        "title": f"深调用链：{ep.get('method', '')} {ep.get('full_path') or ep.get('path', '')}".strip(),
                        "detail": f"功能 `{fkey}` 的入口 `{handler or ep_file}` 跨越 {cdepth} 跳调用，建议评估分层职责拆分",
                    }
                )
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

        # Async jobs / cron / queue consumers & GraphQL resolvers
        for entry_kind in ("job", "graphql"):
            k_entries = [e for e in stats["entries"] if e["kind"] == entry_kind]
            for ep in k_entries[:15]:
                handler = ep.get("handler") or ""
                ep_file = ep["file"]
                ep_nid = symbol_lookup.get((ep_file, handler)) if handler else None
                tree = trace_call_tree(ep_nid, max_depth=7, max_nodes=24) if ep_nid else None
                max_depth_feat = max(max_depth_feat, _tree_max_depth(tree))
                chain_tbls, chain_exts = collect_tree_sinks(tree) if tree else ({}, set())
                call_chains.append(
                    {
                        "kind": entry_kind,
                        "method": ep.get("method", ""),
                        "path": ep.get("path", ""),
                        "full_path": ep.get("full_path", ep.get("path", "")),
                        "norm_path": ep.get("full_path", ep.get("path", "")),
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
            pg_syms = sorted(symbols_by_file.get(pg_file, []), key=lambda n: -symbol_business_score(n))[:3]
            pg_trees = [trace_call_tree(n["id"], max_depth=3, max_nodes=14) for n in pg_syms]
            for pt in pg_trees:
                max_depth_feat = max(max_depth_feat, _tree_max_depth(pt))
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

        # Coupling & complexity metrics (#27)
        fan_in = len(stats.get("used_by") or {})
        fan_out = len(stats.get("depends_on") or {})
        instability = round(fan_out / (fan_in + fan_out), 2) if (fan_in + fan_out) > 0 else 0.0
        stats["coupling"] = {
            "fan_in": fan_in,
            "fan_out": fan_out,
            "instability": instability,
            "max_call_depth": max_depth_feat,
            "endpoint_count": len(api_entries),
            "job_count": sum(1 for c in call_chains if c["kind"] == "job"),
            "graphql_count": sum(1 for c in call_chains if c["kind"] == "graphql"),
        }

    module_stats = group_stats(file_module)
    residual_stats = group_stats({f: m for f, m in file_module.items() if not file_feature.get(f)})
    for key, stats in residual_stats.items():
        stats["module_file_count"] = module_stats[key]["file_count"]
        stats["entries"] = [dict(e, file=f) for f in stats["files"] for e in entries_by_file.get(f, [])]

    layer_stats = group_stats(file_layer)

    # Detect architectural smells (circular dependencies, cyclic layers, god files, god features, deep call chains)
    smells: list[dict[str, str]] = []
    # 1. Mutual feature dependencies
    seen_pairs: set[tuple[str, str]] = set()
    for fa, sa in feature_stats.items():
        for fb, cnt in sa["depends_on"].items():
            if fb in feature_stats and fa in feature_stats[fb]["depends_on"]:
                pair: tuple[str, str] = (fa, fb) if fa <= fb else (fb, fa)
                if pair not in seen_pairs:
                    seen_pairs.add(pair)
                    smells.append(
                        {
                            "kind": "circular_dep",
                            "title": f"业务模块双向依赖：{fa} ↔ {fb}",
                            "detail": f"{fa}→{fb}（{cnt}条），{fb}→{fa}（{feature_stats[fb]['depends_on'][fa]}条）",
                        }
                    )
    # 2. Cyclic architectural layers
    seen_layer_pairs: set[tuple[str, str]] = set()
    for la, lsa in layer_stats.items():
        for lb, cnt in lsa["depends_on"].items():
            if lb in layer_stats and la in layer_stats[lb]["depends_on"]:
                lpair: tuple[str, str] = (la, lb) if la <= lb else (lb, la)
                if lpair not in seen_layer_pairs:
                    seen_layer_pairs.add(lpair)
                    smells.append(
                        {
                            "kind": "circular_layer",
                            "title": f"架构分层循环依赖：{la} ↔ {lb}",
                            "detail": f"{la}→{lb}（{cnt}条），{lb}→{la}（{layer_stats[lb]['depends_on'][la]}条）",
                        }
                    )
    # 3. Oversized files (by symbol count)
    big_files = sorted(((len(syms), f) for f, syms in symbols_by_file.items()), reverse=True)[:5]
    for cnt, bf in big_files:
        if cnt >= 60:
            smells.append({"kind": "god_file", "title": f"超大文件：{bf}", "detail": f"单文件包含 {cnt} 个符号，建议关注职责拆分"})
    # 4. Oversized god features (>= 35 files or >= 25 APIs)
    for fk, fstat in sorted(feature_stats.items()):
        ep_cnt = int((fstat.get("coupling") or {}).get("endpoint_count", 0))
        if fstat["file_count"] >= 35 or ep_cnt >= 25:
            smells.append(
                {
                    "kind": "god_feature",
                    "title": f"超大业务模块：{fk}",
                    "detail": f"包含 {fstat['file_count']} 个文件与 {ep_cnt} 个接口，建议按子域拆分为独立模块",
                }
            )
    # 5. Deep call chains (capped to top 5)
    smells.extend(deep_chain_smells[:5])

    total_jobs = sum(int((s.get("coupling") or {}).get("job_count", 0)) for s in feature_stats.values())
    total_graphql = sum(int((s.get("coupling") or {}).get("graphql_count", 0)) for s in feature_stats.values())

    out: dict[str, Any] = {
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
            "jobs": total_jobs,
            "graphql": total_graphql,
        },
        "layers": layer_stats,
        "features": dict(sorted(feature_stats.items(), key=lambda kv: (-kv[1]["file_count"], kv[0]))),
        "modules": dict(sorted(module_stats.items())),
        "other_modules": dict(sorted(residual_stats.items())),
        "smells": smells,
        "file_to_feature": file_feature,
        "graph_dir": str(graph_dir),
    }
    out["health_score"] = compute_health_score(out)
    return out


def _strip_proxy_prefix(norm_path: str, extra_prefixes: tuple[str, ...] = ()) -> str:
    """Strip common reverse-proxy gateway prefixes plus optional custom project proxy_prefixes."""
    for pfx in extra_prefixes:
        clean = "/" + pfx.strip("/")
        if clean != "/" and norm_path.startswith(clean + "/"):
            return normalize_url_template(norm_path[len(clean) :])
    stripped = re.sub(r"^/(?:proxy|gateway|backend|server|service)(?=/)", "", norm_path)
    return normalize_url_template(stripped) if stripped != norm_path else ""


def link_fullstack_repos(
    fe_data: dict[str, Any],
    be_data: dict[str, Any],
    *,
    project_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Match Frontend API calls to Backend API endpoints and build unified full-stack features."""
    cfg = project_config or {}
    extra_proxies = tuple(str(p) for p in (cfg.get("proxy_prefixes") or []) if str(p).strip())

    # Index backend API endpoints by normalized path & (method, norm_path)
    be_by_method_path: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    be_by_path: dict[str, list[dict[str, Any]]] = defaultdict(list)
    all_be_api_items: list[dict[str, Any]] = []

    for fkey, fstat in be_data["features"].items():
        for ch in fstat.get("call_chains", []):
            if ch["kind"] != "api":
                continue
            item = {**ch, "be_feature": fkey}
            all_be_api_items.append(item)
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
            all_be_api_items.append(item)
            be_by_method_path[(item["method"].upper(), np)].append(item)
            be_by_path[np].append(item)

    matched_links: list[dict[str, Any]] = []
    fe_to_be_feature_votes: dict[str, Counter[str]] = defaultdict(Counter)
    unmatched_fe_list: list[dict[str, Any]] = []

    def _lookup_backend(method: str, candidate_path: str) -> list[dict[str, Any]] | None:
        if method and method != "ANY":
            cands = be_by_method_path.get((method, candidate_path))
            if cands:
                return cands
            # Only fall back to wildcard-method backend routes (ANY), never a conflicting HTTP verb
            return be_by_method_path.get(("ANY", candidate_path))
        return be_by_path.get(candidate_path)

    def match_call(fe_feat: str, call_entry: dict[str, Any]) -> None:
        np = normalize_url_template(call_entry.get("path", ""))
        if not np:
            return
        method = (call_entry.get("method") or "").upper()
        cands = _lookup_backend(method, np)
        matched_np = np
        if not cands:
            alt_np = _strip_proxy_prefix(np, extra_proxies)
            if alt_np and alt_np != np and len([s for s in alt_np.split("/") if s]) >= 1:
                cands = _lookup_backend(method, alt_np)
                if cands:
                    matched_np = alt_np
        if not cands:
            unmatched_fe_list.append(
                {
                    "fe_feature": fe_feat,
                    "method": method or "GET",
                    "url": call_entry.get("path", ""),
                    "norm_path": np,
                    "handler": call_entry.get("handler", ""),
                    "file": call_entry.get("file", ""),
                    "line": call_entry.get("line", 0),
                }
            )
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
                "norm_path": matched_np,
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

    matched_be_keys = {(lk["be_file"], lk["be_line"], lk["method"]) for lk in dedup_links}
    unmatched_be_list = [
        {
            "be_feature": ep["be_feature"],
            "method": (ep.get("method") or "").upper(),
            "path": ep.get("full_path") or ep.get("path", ""),
            "handler": ep.get("handler", ""),
            "file": ep.get("file", ""),
            "line": ep.get("line", 0),
        }
        for ep in all_be_api_items
        if (ep.get("file", ""), ep.get("line", 0), (ep.get("method") or "").upper()) not in matched_be_keys
    ]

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
            base_key = unified_key
            n = 1
            while True:
                candidate = f"{base_key}_fe" if n == 1 else f"{base_key}_fe{n}"
                if candidate not in feature_pairs:
                    unified_key = candidate
                    break
                n += 1

        links_here = [
            lk for lk in dedup_links
            if lk["fe_feature"] == fe_key or (be_key and lk["be_feature"] == be_key)
        ]
        merged_tables: dict[str, set[str]] = defaultdict(set)
        if be_stat:
            for t, ops in be_stat.get("tables", {}).items():
                merged_tables[t].update(ops)
        for lk in links_here:
            for t, ops in (lk.get("tables") or {}).items():
                merged_tables[t].update(ops)

        be_chains = be_stat.get("call_chains", []) if be_stat else []
        feature_pairs[unified_key] = {
            "key": unified_key,
            "fe_key": fe_key,
            "be_key": be_key,
            "name_hints": sorted(set(fe_stat.get("name_hints", [])) | set(be_stat.get("name_hints", []) if be_stat else [])),
            "menu_groups": fe_stat.get("menu_groups", []) or (be_stat.get("menu_groups", []) if be_stat else []),
            "fe_pages": [c for c in fe_stat.get("call_chains", []) if c["kind"] == "page"],
            "be_apis": [c for c in be_chains if c["kind"] == "api"],
            "be_jobs": [c for c in be_chains if c["kind"] == "job"],
            "be_graphql": [c for c in be_chains if c["kind"] == "graphql"],
            "fullstack_links": links_here,
            "fe_files": fe_stat.get("files", []),
            "be_files": be_stat.get("files", []) if be_stat else [],
            "tables": {t: sorted(ops) for t, ops in sorted(merged_tables.items())},
            "external_services": sorted(set(be_stat.get("external_services", []) if be_stat else [])),
            "statuses": sorted(set(fe_stat.get("statuses", [])) | set(be_stat.get("statuses", []) if be_stat else [])),
            "depends_on": be_stat.get("depends_on", {}) if be_stat else fe_stat.get("depends_on", {}),
            "used_by": be_stat.get("used_by", {}) if be_stat else fe_stat.get("used_by", {}),
            "coupling": (be_stat.get("coupling") if be_stat else None) or fe_stat.get("coupling") or {},
        }

    # Add backend-only features (no matched FE feature yet)
    for be_key, be_stat in be_data["features"].items():
        if be_key in used_be:
            continue
        links_here = [lk for lk in dedup_links if lk["be_feature"] == be_key]
        be_chains = be_stat.get("call_chains", [])
        feature_pairs[be_key] = {
            "key": be_key,
            "fe_key": None,
            "be_key": be_key,
            "name_hints": be_stat.get("name_hints", []),
            "menu_groups": be_stat.get("menu_groups", []),
            "fe_pages": [],
            "be_apis": [c for c in be_chains if c["kind"] == "api"],
            "be_jobs": [c for c in be_chains if c["kind"] == "job"],
            "be_graphql": [c for c in be_chains if c["kind"] == "graphql"],
            "fullstack_links": links_here,
            "fe_files": sorted({lk["fe_file"] for lk in links_here if lk["fe_file"]}),
            "be_files": be_stat.get("files", []),
            "tables": be_stat.get("tables", {}),
            "external_services": be_stat.get("external_services", []),
            "statuses": be_stat.get("statuses", []),
            "depends_on": be_stat.get("depends_on", {}),
            "used_by": be_stat.get("used_by", {}),
            "coupling": be_stat.get("coupling") or {},
        }

    result: dict[str, Any] = {
        "mode": "fullstack",
        "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "frontend": fe_data,
        "backend": be_data,
        "matched_route_count": len(dedup_links),
        "unmatched_fe_calls_count": len(unmatched_fe_list),
        "unmatched_be_apis_count": len(unmatched_be_list),
        "unmatched_fe_calls": sorted(unmatched_fe_list, key=lambda x: (x["file"], x["line"], x["url"]))[:60],
        "unmatched_be_apis": sorted(unmatched_be_list, key=lambda x: (x["file"], x["line"], x["path"]))[:60],
        "matched_links": dedup_links,
        "unified_features": dict(
            sorted(
                feature_pairs.items(),
                key=lambda kv: (-(len(kv[1]["be_files"]) + len(kv[1]["fe_files"])), kv[0]),
            )
        ),
    }
    result["health_score"] = compute_health_score(result)
    return result


def _repo_block_for_graph(graph_dir: Path, codemap_data: dict[str, Any]) -> dict[str, Any] | None:
    """Return the analyze_single_repo block that owns ``graph_dir``."""
    try:
        wanted = graph_dir.resolve()
    except OSError:
        wanted = graph_dir
    if codemap_data.get("mode") == "fullstack":
        for side in ("backend", "frontend"):
            block = codemap_data.get(side) or {}
            raw = block.get("graph_dir")
            if not raw:
                continue
            try:
                if Path(str(raw)).resolve() == wanted:
                    return block
            except OSError:
                if str(raw) == str(graph_dir):
                    return block
        return None
    raw = codemap_data.get("graph_dir")
    if raw:
        try:
            if Path(str(raw)).resolve() == wanted:
                return codemap_data
        except OSError:
            if str(raw) == str(graph_dir):
                return codemap_data
    if codemap_data.get("repo"):
        return codemap_data
    return None


def _add_framework_impact_edges(
    graph_dir: Path,
    codemap_data: dict[str, Any],
    nodes: dict[str, dict[str, Any]],
    clean_calls: list[dict[str, Any]],
    import_reach: dict[str, set[str]],
    rev: dict[str, list[tuple[str, str]]],
) -> None:
    """Add reverse FastAPI Depends and Java implements_bridge edges for impact queries."""
    block = _repo_block_for_graph(graph_dir, codemap_data)
    if not block or not block.get("repo"):
        return
    repo = Path(str(block["repo"]))
    if not repo.is_dir():
        return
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
        meta = extract_repo_metadata(repo, in_roots, roots, excludes=list(block.get("excludes") or []))
    except OSError:
        return

    java_impl_map: dict[str, list[dict[str, str]]] = meta.get("java_impl_map") or {}
    java_iface_file_to_impls: dict[str, list[str]] = defaultdict(list)
    for src, classes in (meta.get("java_classes_by_file") or {}).items():
        for cls in classes:
            if cls.get("kind") == "interface" and cls.get("name") in java_impl_map:
                for impl in java_impl_map[cls["name"]]:
                    java_iface_file_to_impls[src].append(impl["file"])

    for edge in clean_calls:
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
                rev[impl_nid].append((edge["target"], "implements_bridge"))

    for sf, handler, dep_name in meta.get("depends_edges") or []:
        handler_id = symbol_lookup.get((sf, symbol_label(handler)))
        dep_short = symbol_label(dep_name.rsplit(".", 1)[-1])
        if not handler_id:
            continue
        for cand_file in [sf, *import_reach.get(sf, set())]:
            dep_id = symbol_lookup.get((cand_file, dep_short))
            if dep_id and dep_id != handler_id:
                rev[dep_id].append((handler_id, "depends"))
                break


def query_impact(graph_dir: Path, symbol_query: str, codemap_data: dict[str, Any], depth: int = 4) -> dict[str, Any]:
    """Reverse-trace who calls symbol_query up to top-level APIs, Jobs, GraphQL ops, and Frontend Pages."""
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

    _add_framework_impact_edges(graph_dir, codemap_data, nodes, clean_calls, import_reach, rev)

    visited: dict[str, int] = {}
    q = deque((sid, 0) for sid in seeds)
    for sid in seeds:
        visited[sid] = 0
    impacted_files: set[str] = set()
    for sid in seeds:
        ssf = (nodes[sid].get("source_file") or "").replace("\\", "/")
        if ssf:
            impacted_files.add(ssf)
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

    # Map impacted files & exact handlers -> features, backend APIs, jobs, GraphQL, frontend pages, and DB tables
    impacted_features: set[str] = set()
    impacted_apis: list[dict[str, Any]] = []
    impacted_jobs: list[dict[str, Any]] = []
    impacted_graphql: list[dict[str, Any]] = []
    seen_api_sigs: set[tuple[str, str, str, str, int]] = set()
    impacted_pages: list[dict[str, Any]] = []
    impacted_tables: dict[str, set[str]] = defaultdict(set)
    impacted_handlers_by_file: dict[str, set[str]] = defaultdict(set)
    handler_relations = CALL_RELATIONS | {"depends", "implements_bridge"}
    for sy in impacted_symbols:
        if sy["relation"] in handler_relations and sy["file"] and sy["symbol"]:
            impacted_handlers_by_file[sy["file"]].add(sy["symbol"])
    for sid in seeds:
        sn = nodes[sid]
        ssf = (sn.get("source_file") or "").replace("\\", "/")
        slbl = symbol_label(sn.get("label") or "")
        if ssf and slbl:
            impacted_handlers_by_file[ssf].add(slbl)

    def check_repo_data(rdata: dict[str, Any]) -> None:
        f2f = rdata.get("file_to_feature", {})
        for f in impacted_files:
            if f2f.get(f):
                impacted_features.add(f2f[f])
        for fkey, fstat in rdata.get("features", {}).items():
            if fkey in impacted_features:
                for tbl, ops in (fstat.get("tables") or {}).items():
                    impacted_tables[tbl].update(ops)
            for ch in fstat.get("call_chains", []):
                ck = ch.get("kind")
                if ck in ("api", "job", "graphql") and ch["file"] in impacted_files:
                    exact_handlers = impacted_handlers_by_file.get(ch["file"])
                    if exact_handlers and ch.get("handler") and ch["handler"] not in exact_handlers:
                        continue
                    sig = (fkey, ch["method"], ch["full_path"], ch["file"], int(ch.get("line") or 0))
                    if sig in seen_api_sigs:
                        continue
                    seen_api_sigs.add(sig)
                    for tbl, ops in (ch.get("tables") or {}).items():
                        impacted_tables[tbl].update(ops)
                    rec = {"feature": fkey, "method": ch["method"], "path": ch["full_path"], "handler": ch.get("handler", ""), "file": ch["file"], "line": ch["line"]}
                    if ck == "api":
                        impacted_apis.append(rec)
                    elif ck == "job":
                        impacted_jobs.append(rec)
                    else:
                        impacted_graphql.append(rec)
                elif ck == "page" and ch["file"] in impacted_files:
                    impacted_pages.append({"feature": fkey, "path": ch["path"], "title": ch["title"], "file": ch["file"]})

    if codemap_data.get("mode") == "fullstack":
        check_repo_data(codemap_data["backend"])
        check_repo_data(codemap_data["frontend"])
        api_pairs = {
            ((a.get("method") or "").upper(), normalize_url_template(a.get("path", "")))
            for a in impacted_apis
        }
        seen_pages: set[tuple[str, str, str]] = {
            (p.get("feature", ""), p.get("path", ""), p.get("file", "")) for p in impacted_pages
        }
        for lk in codemap_data.get("matched_links", []):
            lk_method = (lk.get("method") or "").upper()
            lk_path = lk.get("norm_path") or ""
            if any(
                p == lk_path and (not m or m == "ANY" or not lk_method or lk_method == "ANY" or m == lk_method)
                for m, p in api_pairs
            ):
                sig = (lk.get("fe_feature", ""), lk.get("fe_url", ""), lk.get("fe_file", ""))
                if sig in seen_pages:
                    continue
                seen_pages.add(sig)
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
                "symbol": symbol_label(nodes[s].get("label") or ""),
                "file": (nodes[s].get("source_file") or "").replace("\\", "/"),
                "line": str(nodes[s].get("source_location") or "").lstrip("L"),
            }
            for s in seeds[:10]
        ],
        "impacted_features": sorted(impacted_features),
        "impacted_apis": impacted_apis[:30],
        "impacted_jobs": impacted_jobs[:15],
        "impacted_graphql": impacted_graphql[:15],
        "impacted_pages": impacted_pages[:20],
        "impacted_tables": {t: sorted(ops) for t, ops in sorted(impacted_tables.items())},
        "impacted_symbols": sorted(impacted_symbols, key=lambda x: (x["depth"], x["file"]))[:60],
    }
