"""Deep framework-aware static extractors for codemap.

Supports:
- Python (FastAPI / Flask): APIRouter prefixes, include_router mounts, endpoints,
  Depends(...) injection links, SQL & repository table names, status constants,
  external HTTP/LLM provider hints.
- Java / Kotlin (Spring Boot + Maven multi-module + MyBatis / JPA):
  multi-module src/main/java roots, class+method @RequestMapping paths,
  Interface -> ServiceImpl bridging, MyBatis Mapper.xml & @TableName/@Table SQL tables.
- Frontend JS/TS/Vue/React:
  recursive nested router tree parsing (full paths, parent menu groups, empty default
  children, meta.title / menuCode), axios/fetch API call extraction with constant
  template interpolation, Express/NestJS backend routes.
- Go (Gin / Echo / Fiber) routes & basic SQL extraction.
"""

from __future__ import annotations

import ast
import fnmatch
import os
import posixpath
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

CODE_SUFFIX = re.compile(
    r"\.(py|pyi|js|jsx|ts|tsx|vue|svelte|go|java|kt|cs|rb|php|rs|swift|scala|c|cc|cpp|h|hpp|sql)$",
    re.I,
)

# Common SQL keywords / noise tokens that are NOT real database tables
SQL_STOPWORDS = {
    "select", "from", "where", "and", "or", "not", "in", "is", "null", "true", "false",
    "as", "on", "by", "order", "group", "having", "limit", "offset", "union", "all",
    "distinct", "case", "when", "then", "else", "end", "exists", "set", "values",
    "into", "update", "delete", "insert", "create", "alter", "drop", "table", "index",
    "view", "inner", "left", "right", "outer", "full", "cross", "join", "dual",
    "lateral", "unnest", "generate_series", "information_schema", "pg_catalog",
    "pg_attribute", "pg_class", "pg_namespace", "pg_tables", "sqlite_master",
    "current_timestamp", "now", "count", "sum", "avg", "min", "max", "coalesce",
    "subquery", "tmp", "temp", "t", "a", "b", "c", "r", "u", "s", "x", "y",
    "the", "this", "that", "which", "each", "any", "some", "self", "row", "rows",
    "record", "records", "data", "item", "items", "list", "dict", "str", "int",
    "file", "path", "url", "http", "https", "json", "text", "string", "config",
    "env", "cache", "memory", "redis", "queue", "topic", "stream", "event",
}

# Python FastAPI / Flask regexes
PY_ROUTER = re.compile(r"APIRouter\s*\(([^)]*)\)", re.S)
PY_PREFIX = re.compile(r"prefix\s*=\s*[\"']([^\"']*)[\"']")
PY_TAGS = re.compile(r"tags\s*=\s*\[([^\]]*)\]", re.S)
PY_ENDPOINT_BLOCK = re.compile(
    r"@(?P<obj>\w+)\.(?P<method>get|post|put|delete|patch|websocket|route)\s*\(\s*"
    r"(?:path\s*=\s*)?[\"'](?P<path>[^\"']*)[\"'](?P<args>[^)]*)\)"
    r"(?:\s*@[A-Za-z0-9_.\(\)\s,\"'=\[\]{}:/-]+)*"
    r"\s*(?:async\s+)?def\s+(?P<handler>[A-Za-z_]\w*)\s*\(",
    re.S,
)
PY_INCLUDE_ROUTER = re.compile(
    r"include_router\s*\(\s*([A-Za-z0-9_.]+)(?:[^)]*prefix\s*=\s*[\"']([^\"']+)[\"'])?",
    re.S,
)
PY_API_PREFIX_SETTING = re.compile(
    r"api_prefix\s*(?::\s*str)?\s*=\s*[\"'](/[^\"']+)[\"']",
)
PY_DEPENDS = re.compile(r"Depends\s*\(\s*([A-Za-z_][A-Za-z0-9_.]*)\s*\)")
PY_TABLE_DEFAULT = re.compile(
    r"\b(?:[a-z_]*table(?:_name)?|__tablename__|db_table)\s*(?::\s*str)?\s*=\s*[\"']([a-zA-Z][a-zA-Z0-9_]{2,60})[\"']"
)
PY_STATUS_CONST = re.compile(
    r"\b(?:STATUS_[A-Z0-9_]+|[A-Z0-9_]+_STATUS)\s*(?::\s*\w+)?\s*=\s*[\"']([^\"']{1,40})[\"']"
)
PY_ENUM_CLASS = re.compile(
    r"class\s+(\w*(?:Status|State|Stage|Step|Phase)\w*)\s*\([^)]*Enum[^)]*\)\s*:",
)

# SQL statements inside Python/Java/XML/SQL strings
SQL_READ_RE = re.compile(
    r"\b(?:FROM|JOIN)\s+[`\"'\[]?([a-zA-Z_][a-zA-Z0-9_]*(?:\.[a-zA-Z_][a-zA-Z0-9_]*)?)[`\"'\]]?",
    re.I,
)
SQL_WRITE_RE = re.compile(
    r"\b(?:INSERT\s+(?:IGNORE\s+)?INTO|UPDATE|DELETE\s+FROM|REPLACE\s+INTO|MERGE\s+INTO)\s+"
    r"[`\"'\[]?([a-zA-Z_][a-zA-Z0-9_]*(?:\.[a-zA-Z_][a-zA-Z0-9_]*)?)[`\"'\]]?",
    re.I,
)

# Java Spring Boot & MyBatis regexes
JAVA_PACKAGE = re.compile(r"^\s*package\s+([a-zA-Z0-9_.]+)\s*;", re.M)
JAVA_CLASS_DECL = re.compile(
    r"\b(?:public\s+)?(?:abstract\s+)?(class|interface|enum)\s+([A-Za-z_]\w*)"
    r"(?:\s*<[^>]+>)?(?:\s+extends\s+([A-Za-z0-9_.,\s<>]+?))?"
    r"(?:\s+implements\s+([A-Za-z0-9_.,\s<>]+?))?\s*\{",
    re.S,
)
JAVA_CLASS_MAPPING = re.compile(
    r"@RequestMapping\s*\(\s*(?:(?:value|path)\s*=\s*)?\{?\s*\"([^\"]+)\"",
)
JAVA_METHOD_MAPPING = re.compile(
    r"@(Get|Post|Put|Delete|Patch|Request)Mapping\s*\(\s*"
    r"(?:(?:value|path)\s*=\s*)?\{?\s*(?:\"([^\"]*)\")?[^)]*\)"
    r"(?:\s*@[A-Za-z0-9_]+(?:\([^)]*\))?)*"
    r"\s*(?:public|protected|private)?\s*(?:static\s+)?[A-Za-z0-9_<>,\s\[\]?]+\s+([a-zA-Z_]\w*)\s*\(",
    re.S,
)
JAVA_TABLE_ANNOT = re.compile(
    r"@Table(?:Name)?\s*\(\s*(?:(?:value|name)\s*=\s*)?\"([a-zA-Z_][a-zA-Z0-9_]*)\"",
)
JAVA_TAG_ANNOT = re.compile(
    r"@(?:Tag|Api)\s*\([^)]*(?:name|tags)\s*=\s*\"([^\"]+)\"",
)
JAVA_OP_ANNOT = re.compile(
    r"@(?:Operation|ApiOperation)\s*\([^)]*(?:summary|value)\s*=\s*\"([^\"]+)\"",
)
XML_NAMESPACE = re.compile(r"<mapper\s+[^>]*namespace\s*=\s*\"([^\"]+)\"")
XML_STMT_BLOCK = re.compile(
    r"<(select|insert|update|delete)\s+[^>]*id\s*=\s*\"([^\"]+)\"[^>]*>(.*?)</\1>",
    re.S | re.I,
)

# JS / TS / Vue / Express / Go regexes
JS_ENDPOINT = re.compile(
    r"\b(?:router|app)\.(get|post|put|delete|patch)\s*\(\s*[\"'`]([^\"'`]+)[\"'`]\s*,\s*([A-Za-z0-9_$.]+)?",
)
GO_ENDPOINT = re.compile(
    r"\.(GET|POST|PUT|DELETE|PATCH|Handle)\s*\(\s*\"([^\"]+)\"\s*,\s*([A-Za-z0-9_.]+)",
)
FRONT_CALL = re.compile(
    r"\b(?:request|http|axios|service|api|instance|client)\s*\.\s*(get|post|put|delete|patch)\s*"
    r"(?:<[^>]*>)?\s*\(\s*[\"'`]([^\"'`]+)[\"'`]",
)
FRONT_OBJ_CALL = re.compile(
    r"\b(?:request|http|axios|service|api|instance|client)\s*(?:<[^>]*>)?\s*\(\s*\{([^{}]{0,400})\}",
    re.S,
)
FRONT_URL_FIELD = re.compile(r"\burl\s*:\s*[\"'`]([^\"'`]+)[\"'`]")
FRONT_METHOD_FIELD = re.compile(r"\bmethod\s*:\s*[\"'`](get|post|put|delete|patch)[\"'`]", re.I)
CONST_STR = re.compile(
    r"\b(?:export\s+)?(?:const|let|var)\s+([A-Za-z_]\w*)\s*(?::\s*\w+)?\s*=\s*[\"'`]([^\"'`$]*)[\"'`]"
)
TEMPLATE_VAR = re.compile(r"\$\{([A-Za-z_]\w*)\}")
JS_FUNC_DEF = re.compile(
    r"(?:export\s+)?(?:async\s+)?(?:function\s+([A-Za-z_]\w*)|(?:const|let)\s+([A-Za-z_]\w*)\s*=\s*(?:async\s*)?\([^)]*\)\s*(?::[^=]+)?=>)",
)

# External service / LLM / HTTP hints
EXTERNAL_HINT_PATTERNS = [
    ("LLM/大模型", re.compile(r"\b(openai|anthropic|gemini|chat\.completions|llm_client|vlm|dashscope|ollama|deepseek)\b", re.I)),
    ("外部HTTP接口", re.compile(r"\b(httpx\.|aiohttp\.|requests\.(?:get|post|put)|RestTemplate|WebClient|FeignClient|OkHttpClient)\b")),
    ("对象存储/文件", re.compile(r"\b(minio|oss2|boto3|s3_client|storage_provider|upload_file)\b", re.I)),
    ("Redis缓存/锁", re.compile(r"\b(redis|get_auth_user|StringRedisTemplate)\b", re.I)),
    ("消息队列/异步任务", re.compile(r"\b(celery|kafka|rabbitmq|rocketmq|BackgroundTasks|asyncio\.create_task|@Async)\b")),
    ("OCR/ASR语音识别", re.compile(r"\b(ocr_client|asr_provider|whisper|paddleocr)\b", re.I)),
    ("PPT/Excel文档生成", re.compile(r"\b(python-pptx|pptx\.Presentation|openpyxl|pandas\.ExcelWriter|EasyExcel|poi)\b", re.I)),
]


def line_no(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


# Directories MyBatis XML discovery never needs to enter. User --exclude
# patterns are applied on top of this list; symlinks are not followed.
_TREE_SKIP_DIRS = {"target", "build", "node_modules", ".git", ".idea", ".codemap"}


def join_url_path(parent: str, child: str) -> str:
    p = (parent or "").strip()
    c = (child or "").strip()
    if c.startswith("http://") or c.startswith("https://"):
        return c
    if c.startswith("/"):
        if not p or p == "/":
            return c
        if c.startswith(p.rstrip("/") + "/") or c == p.rstrip("/"):
            return c
        return p.rstrip("/") + c
    if not p:
        return "/" + c.lstrip("/") if c else "/"
    if not c:
        return p if p.startswith("/") else "/" + p
    return (p if p.startswith("/") else "/" + p).rstrip("/") + "/" + c.lstrip("/")


def _chain_prefix(*parts: str) -> str:
    """Join URL prefixes, skipping empty pieces so '' + '' does not become '/'."""
    out = ""
    for part in parts:
        if not part:
            continue
        out = join_url_path(out, part) if out else part
    return out


def normalize_frontend_import(target: str, router_file: str, source_root: str = "") -> str:
    """Resolve a Vue/React dynamic import to a repo-relative posix path.

    ``Path`` does not collapse ``..``, so ``src/router`` + ``../views/Page.vue``
    would stay ``src/router/../views/Page.vue`` and miss every later file index.
    """
    target = (target or "").replace("\\", "/")
    if target.startswith("@/"):
        rest = target[2:]
        target = f"{source_root}/{rest}" if source_root else rest
        return posixpath.normpath(target)
    if target.startswith("./") or target.startswith("../"):
        rel_dir = posixpath.dirname(router_file.replace("\\", "/"))
        return posixpath.normpath(posixpath.join(rel_dir, target))
    return target


def _glob_match(path: list[str], pat: list[str]) -> bool:
    """Match posix path segments against a glob that understands ``**``."""
    if not pat:
        return not path
    head, rest = pat[0], pat[1:]
    if head == "**":
        if _glob_match(path, rest):
            return True
        if path and _glob_match(path[1:], pat):
            return True
        return False
    if not path:
        return False
    if fnmatch.fnmatchcase(path[0], head):
        return _glob_match(path[1:], rest)
    return False


def _path_under_base(rel_dir: str, base: str) -> bool:
    if rel_dir == base or fnmatch.fnmatchcase(rel_dir, base):
        return True
    base_parts = [p for p in base.split("/") if p]
    rel_parts = [p for p in rel_dir.split("/") if p]
    if len(rel_parts) < len(base_parts):
        return False
    return all(fnmatch.fnmatchcase(r, b) for r, b in zip(rel_parts, base_parts))


def directory_is_excluded(rel_dir: str, patterns: list[str]) -> bool:
    """True when an exclude pattern covers this whole directory tree."""
    rel_dir = rel_dir.replace("\\", "/").strip("/")
    if not rel_dir:
        return False
    parts = rel_dir.split("/")
    if any(seg in _TREE_SKIP_DIRS for seg in parts):
        return True
    for raw in patterns:
        p = raw.replace("\\", "/").strip("/")
        if not p:
            continue
        if p.endswith("/**"):
            base = p[:-3]
            if not base:
                continue
            if base.startswith("**/"):
                seg = base[3:]
                if seg and any(fnmatch.fnmatchcase(part, seg) for part in parts):
                    return True
            elif _path_under_base(rel_dir, base):
                return True
        elif not any(c in p for c in "*?["):
            if rel_dir == p or rel_dir.startswith(p + "/") or p in parts:
                return True
    return False


def path_is_excluded(rel: str, patterns: list[str]) -> bool:
    """True when a repo-relative path matches a glob exclude or a skipped directory."""
    rel = rel.replace("\\", "/").strip("/")
    if not rel:
        return False
    parts = rel.split("/")
    if any(seg in _TREE_SKIP_DIRS for seg in parts):
        return True
    parent = "/".join(parts[:-1])
    if parent and directory_is_excluded(parent, patterns):
        return True
    for raw in patterns:
        p = raw.replace("\\", "/").strip("/")
        if not p:
            continue
        if _glob_match(parts, [seg for seg in p.split("/") if seg]):
            return True
    return False


def _iter_suffix_files(repo: Path, suffix: str, excludes: list[str]):
    """Yield ``(rel_posix, path)`` without following directory symlinks."""
    suffix = suffix.lower()
    try:
        walker = os.walk(repo, followlinks=False)
    except OSError:
        return
    for dirpath, dirnames, filenames in walker:
        kept: list[str] = []
        base = Path(dirpath)
        for name in dirnames:
            full = base / name
            if name in _TREE_SKIP_DIRS or full.is_symlink():
                continue
            try:
                rel = full.relative_to(repo).as_posix()
            except ValueError:
                continue
            if directory_is_excluded(rel, excludes):
                continue
            kept.append(name)
        dirnames[:] = kept
        for name in filenames:
            if not name.lower().endswith(suffix):
                continue
            full = base / name
            try:
                rel = full.relative_to(repo).as_posix()
            except ValueError:
                continue
            if path_is_excluded(rel, excludes):
                continue
            yield rel, full


def _is_valid_table(name: str) -> bool:
    clean = name.strip().strip("`\"'[]")
    if not clean:
        return False
    if "." in clean:
        schema, tbl = clean.split(".", 1)
        if schema.lower() in ("pg_catalog", "information_schema", "sys", "performance_schema"):
            return False
        clean = tbl
    low = clean.lower()
    if len(low) < 3 or low in SQL_STOPWORDS:
        return False
    if not re.match(r"^[a-z][a-z0-9_]{1,62}$", low):
        return False
    # Filter obvious non-table words unless they contain underscore or typical plural/prefix
    if "_" not in low and low in {
        "name", "type", "status", "result", "error", "value", "index", "count",
        "total", "input", "output", "param", "params", "query", "body", "header",
        "token", "model", "schema", "class", "module", "function", "method",
        "object", "string", "number", "boolean", "array", "field", "column", "columns",
        "message", "content", "title", "label", "level", "state", "states", "stage",
        "source", "target", "parent", "child", "prefix", "suffix", "format",
        "default", "option", "options", "action", "event", "response", "request",
        "client", "server", "service", "router", "route", "handler", "context",
        "session", "project", "version", "detail", "summary", "report",
    }:
        return False
    return True


def extract_sql_tables(text: str, *, strict_sql_context: bool = True, file_path: str = "") -> dict[str, set[str]]:
    """Extract {table_name: {'R', 'W'}} from SQL strings, ORM metadata, or XML."""
    tables: dict[str, set[str]] = defaultdict(set)
    low_fp = file_path.replace("\\", "/").lower()
    # Skip global config/settings files where all table names across the app are merely declared as defaults
    if low_fp.endswith(("config.py", "settings.py", "constants.py")):
        return tables

    # 1. Explicit ORM / repository table defaults (high precision)
    is_repo_or_model = any(
        k in low_fp for k in ("repo", "dao", "mapper", "model", "entity", "db/", "database", "sql", "store")
    )
    if is_repo_or_model or not file_path:
        for m in PY_TABLE_DEFAULT.finditer(text):
            tbl = m.group(1)
            if _is_valid_table(tbl):
                tables[tbl].add("R")
                tables[tbl].add("W")

    for m in JAVA_TABLE_ANNOT.finditer(text):
        tbl = m.group(1)
        if _is_valid_table(tbl):
            tables[tbl].add("R")
            tables[tbl].add("W")

    # 2. SQL DML extraction: require authentic SQL clause structure (prevents matching English docstrings or `from x import y`)
    if strict_sql_context:
        # Match actual string literals (Python/JS/Java) rather than raw code or imports
        str_lits = re.findall(r"(?:\"\"\"|''')([\s\S]{10,3000}?)(?:\"\"\"|''')", text)
        str_lits += re.findall(r"(?<!\")\"([^\n\"]{12,500})\"(?!\")", text)
        str_lits += re.findall(r"(?<!')'([^\n']{12,500})'(?!')", text)
        chunks = [
            c for c in str_lits
            if (
                re.search(r"\bSELECT\b[\s\S]{1,400}\bFROM\b", c, re.I)
                or re.search(r"\bINSERT\s+(?:IGNORE\s+)?INTO\b", c, re.I)
                or re.search(r"\bUPDATE\s+[`\"'\[]?[a-zA-Z_][a-zA-Z0-9_]*[`\"'\]]?\s+SET\b", c, re.I)
                or re.search(r"\bDELETE\s+FROM\b", c, re.I)
            )
            # Exclude Python docstrings / prompt prose that happen to say "select ... from ..."
            and not re.search(r"\bfrom\s+[a-zA-Z0-9_.]+\s+import\b", c)
            and (is_repo_or_model or re.search(r"\b(WHERE|VALUES|SET|LEFT\s+JOIN|INNER\s+JOIN|GROUP\s+BY|ORDER\s+BY|LIMIT|RETURNING)\b", c, re.I))
        ]
    else:
        chunks = [text]

    for chunk in chunks:
        cleaned = re.sub(r"--[^\n]*", " ", chunk)
        cleaned = re.sub(r"/\*[\s\S]*?\*/", " ", cleaned)
        cleaned = re.sub(r"\bfrom\s+[a-zA-Z0-9_.]+\s+import\b", " ", cleaned)
        for m in SQL_WRITE_RE.finditer(cleaned):
            tbl = m.group(1).split(".")[-1]
            if _is_valid_table(tbl):
                tables[tbl].add("W")
        for m in SQL_READ_RE.finditer(cleaned):
            tbl = m.group(1).split(".")[-1]
            if _is_valid_table(tbl):
                tables[tbl].add("R")

    return tables


def _strip_js_comments(text: str) -> str:
    """Replace JS/TS comments with spaces while preserving line count and indices."""
    out = list(text)
    n = len(text)
    i = 0
    in_str: str | None = None
    while i < n:
        ch = text[i]
        if in_str:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_str:
                in_str = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            in_str = ch
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            j = i
            while j < n and text[j] != "\n":
                out[j] = " "
                j += 1
            i = j
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            j = i + 2
            out[i] = " "
            out[i + 1] = " "
            while j < n:
                if text[j] == "*" and j + 1 < n and text[j + 1] == "/":
                    out[j] = " "
                    out[j + 1] = " "
                    j += 2
                    break
                if text[j] != "\n":
                    out[j] = " "
                j += 1
            i = j
            continue
        i += 1
    return "".join(out)


def _find_matching(text: str, open_pos: int, open_ch: str, close_ch: str) -> int:
    depth = 0
    in_str: str | None = None
    i = open_pos
    n = len(text)
    while i < n:
        ch = text[i]
        if in_str:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_str:
                in_str = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            in_str = ch
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _extract_top_level_objects(array_body: str, base_offset: int) -> list[tuple[int, int, str]]:
    objs: list[tuple[int, int, str]] = []
    i = 0
    n = len(array_body)
    in_str: str | None = None
    while i < n:
        ch = array_body[i]
        if in_str:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_str:
                in_str = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            in_str = ch
            i += 1
            continue
        if ch == "{":
            end = _find_matching(array_body, i, "{", "}")
            if end == -1:
                break
            objs.append((base_offset + i, base_offset + end + 1, array_body[i : end + 1]))
            i = end + 1
            continue
        i += 1
    return objs


def parse_frontend_routes(
    text: str,
    router_file: str,
    source_root: str,
) -> list[dict[str, Any]]:
    """Recursively parse nested Vue Router / React Router route objects."""
    clean = _strip_js_comments(text)
    results: list[dict[str, Any]] = []

    def mask_children(obj_text: str) -> tuple[str, list[tuple[int, int, str]]]:
        """Remove children: [...] from obj_text so parent regexes don't match child fields."""
        m = re.search(r"\bchildren\s*:\s*\[", obj_text)
        if not m:
            return obj_text, []
        arr_start = m.end() - 1
        arr_end = _find_matching(obj_text, arr_start, "[", "]")
        if arr_end == -1:
            return obj_text, []
        child_body = obj_text[arr_start + 1 : arr_end]
        child_objs = _extract_top_level_objects(child_body, arr_start + 1)
        masked = obj_text[: m.start()] + " " * (arr_end + 1 - m.start()) + obj_text[arr_end + 1 :]
        return masked, child_objs

    def walk_object(obj_text: str, abs_start: int, parent_path: str, group_title: str) -> None:
        own_text, child_objs = mask_children(obj_text)
        p_m = re.search(r"\bpath\s*:\s*[\"']([^\"']*)[\"']", own_text)
        raw_path = p_m.group(1) if p_m else ""
        full_path = join_url_path(parent_path, raw_path) if (p_m is not None) else parent_path

        # Extract meta fields
        title = ""
        menu_code = ""
        hidden = False
        meta_m = re.search(r"\bmeta\s*:\s*\{", own_text)
        if meta_m:
            m_end = _find_matching(own_text, meta_m.end() - 1, "{", "}")
            if m_end != -1:
                meta_block = own_text[meta_m.end() - 1 : m_end + 1]
                t_m = re.search(r"\btitle\s*:\s*[\"']([^\"']+)[\"']", meta_block)
                c_m = re.search(r"\bmenuCode\s*:\s*[\"']([^\"']+)[\"']", meta_block)
                h_m = re.search(r"\bhidden\s*:\s*true\b", meta_block)
                title = t_m.group(1) if t_m else ""
                menu_code = c_m.group(1) if c_m else ""
                hidden = bool(h_m)

        imp_m = re.search(r"import\s*\(\s*[\"']([^\"']+)[\"']\s*\)", own_text)
        if imp_m:
            target = normalize_frontend_import(imp_m.group(1), router_file, source_root)
            results.append(
                {
                    "kind": "page",
                    "path": full_path,
                    "raw_path": raw_path,
                    "title": title or group_title,
                    "group_title": group_title,
                    "menu_code": menu_code,
                    "hidden": hidden,
                    "file": target,
                    "router": f"{router_file}:{line_no(text, abs_start)}",
                    "line": line_no(text, abs_start),
                }
            )

        next_group = title if (child_objs and title and not group_title) else group_title
        for c_start, _c_end, c_text in child_objs:
            walk_object(c_text, abs_start + c_start, full_path, next_group)

    # Scan route arrays assigned to routes/menuRoutes/constantRoutes/asyncRoutes/createRouter
    # Note: allow TypeScript array type annotations like `menuRoutes: RouteRecordRaw[] = [`
    array_anchors = list(
        re.finditer(
            r"(?:\b(?:routes|menuRoutes|constantRoutes|asyncRoutes|publicRoutes|appRoutes|childRoutes)\b[^=\n]*=\s*\[|\broutes\s*:\s*\[|export\s+default\s*\[)",
            clean,
        )
    )

    seen_spans: set[tuple[int, int]] = set()
    for anc in array_anchors:
        arr_open = anc.end() - 1
        arr_close = _find_matching(clean, arr_open, "[", "]")
        if arr_close == -1:
            continue
        if (arr_open, arr_close) in seen_spans:
            continue
        seen_spans.add((arr_open, arr_close))
        body = clean[arr_open + 1 : arr_close]
        for o_start, _o_end, o_text in _extract_top_level_objects(body, arr_open + 1):
            walk_object(o_text, o_start, "", "")

    return results


def _const_str(node: ast.AST | None) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return ""


def _assigned_names(node: ast.AST) -> list[tuple[str, ast.AST | None]]:
    """Names bound by ``Assign`` or annotated ``AnnAssign`` (``router: APIRouter = ...``)."""
    if isinstance(node, ast.Assign):
        return [(t.id, node.value) for t in node.targets if isinstance(t, ast.Name)]
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return [(node.target.id, node.value)]
    return []


def _call_name(node: ast.AST) -> str:
    if not isinstance(node, ast.Call):
        return ""
    fn = node.func
    if isinstance(fn, ast.Name):
        return fn.id
    if isinstance(fn, ast.Attribute):
        return fn.attr
    return ""


def _extract_python_ast_routes(
    text: str,
    rel_file: str,
    api_global_prefix: str,
    router_mounts: dict[str, list[str]] | None = None,
) -> tuple[list[dict[str, Any]], list[tuple[str, str, str]], set[str]]:
    """Use Python's real AST parser to extract FastAPI/Flask routes, Depends(), and Enum statuses."""
    found_entries: list[dict[str, Any]] = []
    found_depends: list[tuple[str, str, str]] = []
    found_statuses: set[str] = set()
    try:
        tree = ast.parse(text, filename=rel_file)
    except SyntaxError:
        return found_entries, found_depends, found_statuses

    # 1. Discover APIRouter(...) variables: router_var -> (prefix, tags).
    # Only that variable's own prefix is applied. A sibling `@app.get` must
    # not inherit another APIRouter's prefix (the old default_prefix fallback).
    routers: dict[str, tuple[str, list[str]]] = {}
    for node in ast.walk(tree):
        for name, value in _assigned_names(node):
            if isinstance(value, ast.Call) and _call_name(value) in ("APIRouter", "Blueprint"):
                pfx = ""
                tags: list[str] = []
                for kw in value.keywords:
                    if kw.arg in ("prefix", "url_prefix"):
                        pfx = _const_str(kw.value)
                    elif kw.arg == "tags" and isinstance(kw.value, (ast.List, ast.Tuple)):
                        tags = [_const_str(el) for el in kw.value.elts if _const_str(el)]
                routers[name] = (pfx, tags)
            val_str = _const_str(value)
            if val_str and len(val_str) <= 40 and (name.startswith("STATUS_") or name.endswith("_STATUS")):
                found_statuses.add(val_str)
        if isinstance(node, ast.ClassDef) and re.search(r"(?:Status|State|Stage|Step|Phase)", node.name):
            for item in node.body:
                for _name, value in _assigned_names(item):
                    val_str = _const_str(value)
                    if val_str and len(val_str) <= 40:
                        found_statuses.add(val_str)

    # 2. Extract decorated route handlers
    HTTP_METHODS = {"get", "post", "put", "delete", "patch", "websocket", "route", "api_route"}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            if not isinstance(dec, ast.Call) or not isinstance(dec.func, ast.Attribute):
                continue
            meth = dec.func.attr.lower()
            if meth not in HTTP_METHODS:
                continue
            obj_name = dec.func.value.id if isinstance(dec.func.value, ast.Name) else ""
            sub_path = _const_str(dec.args[0]) if dec.args else ""
            summary = ""
            ep_tags: list[str] = []
            for kw in dec.keywords:
                if kw.arg == "path" and not sub_path:
                    sub_path = _const_str(kw.value)
                elif kw.arg == "summary":
                    summary = _const_str(kw.value)
                elif kw.arg == "tags" and isinstance(kw.value, (ast.List, ast.Tuple)):
                    ep_tags = [_const_str(el) for el in kw.value.elts if _const_str(el)]
                elif kw.arg == "dependencies":
                    for sub in ast.walk(kw.value):
                        if isinstance(sub, ast.Call):
                            sfn = sub.func
                            sname = sfn.id if isinstance(sfn, ast.Name) else (sfn.attr if isinstance(sfn, ast.Attribute) else "")
                            if sname == "Depends" and sub.args:
                                arg0 = sub.args[0]
                                dep_t = arg0.id if isinstance(arg0, ast.Name) else (arg0.attr if isinstance(arg0, ast.Attribute) else "")
                                if dep_t:
                                    found_depends.append((rel_file, node.name, dep_t))
            # Check function signature defaults for Depends(...)
            for dflt in list(node.args.defaults) + [d for d in node.args.kw_defaults if d is not None]:
                for sub in ast.walk(dflt):
                    if isinstance(sub, ast.Call):
                        sfn = sub.func
                        sname = sfn.id if isinstance(sfn, ast.Name) else (sfn.attr if isinstance(sfn, ast.Attribute) else "")
                        if sname == "Depends" and sub.args:
                            arg0 = sub.args[0]
                            dep_t = arg0.id if isinstance(arg0, ast.Name) else (arg0.attr if isinstance(arg0, ast.Attribute) else "")
                            if dep_t:
                                found_depends.append((rel_file, node.name, dep_t))

            if obj_name in routers:
                pfx, r_tags = routers[obj_name]
            else:
                pfx, r_tags = "", []
            ep_path = join_url_path(pfx, sub_path)
            mounts = []
            for mount in (router_mounts or {}).get(obj_name, [""]):
                if mount not in mounts:
                    mounts.append(mount)
            if not mounts:
                mounts = [""]
            for mount in mounts:
                mounted = _chain_prefix(mount, ep_path) if mount else ep_path
                # Avoid double-prefixing if the path already starts with api_global_prefix
                full_path = join_url_path(api_global_prefix, mounted) if api_global_prefix else mounted
                found_entries.append(
                    {
                        "kind": "api",
                        "method": "ANY" if meth in ("route", "api_route") else meth.upper(),
                        "path": mounted,
                        "full_path": full_path,
                        "handler": node.name,
                        "summary": summary,
                        "tags": ep_tags or r_tags,
                        "line": dec.lineno,
                    }
                )
    return found_entries, found_depends, found_statuses


def _extract_java_routes(
    text: str,
    body_offset: int,
    cls_prefix: str,
    tags: list[str],
) -> list[dict[str, Any]]:
    """Brace/paren-aware extractor for Spring Boot @GetMapping/@PostMapping/... methods."""
    found: list[dict[str, Any]] = []
    body = text[body_offset:]
    pat = re.compile(r"@(Get|Post|Put|Delete|Patch|Request)Mapping\b")
    for m in pat.finditer(body):
        raw_m = m.group(1).upper()
        method = "ANY" if raw_m == "REQUEST" else raw_m
        pos = m.end()
        sub_path = ""
        # Optional (...) argument block
        ws_pos = pos
        while ws_pos < len(body) and body[ws_pos].isspace():
            ws_pos += 1
        if ws_pos < len(body) and body[ws_pos] == "(":
            close_p = _find_matching(body, ws_pos, "(", ")")
            if close_p != -1:
                arg_str = body[ws_pos + 1 : close_p]
                pm = re.search(r"(?:(?:value|path)\s*=\s*)?\{?\s*\"([^\"]*)\"", arg_str)
                if pm:
                    sub_path = pm.group(1)
                pos = close_p + 1
        # Find enclosing method signature after any stacked annotations
        tail = body[pos : pos + 600]
        hm = re.search(
            r"(?:public|protected|private)\s+(?:static\s+)?(?:final\s+)?(?:<[^>]+>\s+)?[A-Za-z0-9_<>,\s\[\]?]+\s+([a-zA-Z_]\w*)\s*\(",
            tail,
        )
        handler = hm.group(1) if hm else ""
        pre_win = body[max(0, m.start() - 300) : m.start()]
        op_m = JAVA_OP_ANNOT.search(pre_win)
        ep_path = join_url_path(cls_prefix, sub_path)
        found.append(
            {
                "kind": "api",
                "method": method,
                "path": ep_path,
                "full_path": ep_path,
                "handler": handler,
                "summary": op_m.group(1) if op_m else "",
                "tags": tags,
                "line": line_no(text, body_offset + m.start()),
            }
        )
    return found


def _enclosing_js_function(text: str, pos: int) -> str:
    """Find the closest preceding JS/TS function name before pos."""
    snippet = text[max(0, pos - 600) : pos]
    matches = list(JS_FUNC_DEF.finditer(snippet))
    if not matches:
        return ""
    last = matches[-1]
    return last.group(1) or last.group(2) or ""


def _dotted_to_file(repo: Path, parts: list[str], known: set[str]) -> str | None:
    if not parts:
        return None
    rel = "/".join(parts)
    candidates = (f"{rel}.py", f"{rel}/__init__.py")
    for cand in candidates:
        if cand in known or (repo / cand).is_file():
            return cand
    for known_file in known:
        for cand in candidates:
            if known_file.endswith("/" + cand):
                return known_file
    return None


def _module_parts(importer: str, module: str | None, level: int) -> list[str] | None:
    if level:
        pkg = [p for p in importer.replace("\\", "/").split("/") if p not in ("", ".")]
        pkg = pkg[:-1]
        up = level - 1
        if up > len(pkg):
            return None
        if up:
            pkg = pkg[:-up]
        extra = [p for p in (module or "").split(".") if p]
        return pkg + extra
    if not module:
        return None
    return [p for p in module.split(".") if p]


def _string_kw(keywords: list[ast.keyword], names: set[str], constants: dict[str, str]) -> str:
    for kw in keywords:
        if kw.arg in names:
            literal = _const_str(kw.value)
            if literal:
                return literal
            if isinstance(kw.value, ast.Name):
                return constants.get(kw.value.id, "")
    return ""


def _python_router_mounts(repo: Path, files: list[str]) -> dict[str, dict[str, list[str]]]:
    """Map each APIRouter variable to include_router prefixes above its own prefix.

    ``app.include_router(leave_router, prefix="/api/v1")`` where ``leave_router``
    is ``router`` in another module contributes ``/api/v1``. Nested routers
    accumulate parent prefixes too, so pairing does not depend on stripping
    ``/api/v1`` later.
    """
    known = {f.replace("\\", "/") for f in files}
    trees: dict[str, ast.AST] = {}
    for rel in files:
        if not rel.endswith(".py"):
            continue
        try:
            text = (repo / rel).read_text(encoding="utf-8", errors="replace")
            trees[rel] = ast.parse(text, filename=rel)
        except (OSError, SyntaxError):
            continue

    own_prefix: dict[tuple[str, str], str] = {}
    for rel, tree in trees.items():
        for node in ast.walk(tree):
            for name, value in _assigned_names(node):
                if isinstance(value, ast.Call) and _call_name(value) in ("APIRouter", "Blueprint"):
                    own_prefix[(rel, name)] = _string_kw(value.keywords, {"prefix", "url_prefix"}, {})

    app_mounts: list[tuple[tuple[str, str], str]] = []
    children: dict[tuple[str, str], list[tuple[tuple[str, str], str]]] = defaultdict(list)

    for rel, tree in trees.items():
        constants: dict[str, str] = {}
        name_bindings: dict[str, tuple[str, str]] = {}
        module_bindings: dict[str, str] = {}
        for node in ast.walk(tree):
            for name, value in _assigned_names(node):
                literal = _const_str(value)
                if literal:
                    constants[name] = literal
            if isinstance(node, ast.ImportFrom):
                parts = _module_parts(rel, node.module, node.level)
                mod_file = _dotted_to_file(repo, parts, known) if parts else None
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    local = alias.asname or alias.name
                    if parts:
                        sub = _dotted_to_file(repo, parts + [alias.name], known)
                        if sub:
                            module_bindings[local] = sub
                    if mod_file:
                        name_bindings[local] = (mod_file, alias.name)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    parts = [p for p in alias.name.split(".") if p]
                    mod_file = _dotted_to_file(repo, parts, known)
                    if mod_file and (alias.asname or "." not in alias.name):
                        module_bindings[alias.asname or alias.name] = mod_file

        def resolve(expr: ast.AST) -> tuple[str, str] | None:
            if isinstance(expr, ast.Name):
                if expr.id in name_bindings:
                    return name_bindings[expr.id]
                if (rel, expr.id) in own_prefix:
                    return (rel, expr.id)
                return None
            if isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name):
                bound = module_bindings.get(expr.value.id)
                if bound:
                    return (bound, expr.attr)
            return None

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if node.func.attr != "include_router" or not node.args:
                continue
            child = resolve(node.args[0])
            if not child:
                continue
            inc = _string_kw(node.keywords, {"prefix"}, constants)
            parent = resolve(node.func.value)
            if parent and parent in own_prefix:
                children[parent].append((child, inc))
            else:
                app_mounts.append((child, inc))

    mounted: dict[tuple[str, str], list[str]] = defaultdict(list)

    def walk(key: tuple[str, str], inherited: str, seen: set[tuple[str, str]]) -> None:
        if key in seen:
            return
        seen = seen | {key}
        mounted[key].append(inherited)
        base = _chain_prefix(inherited, own_prefix.get(key, ""))
        for child, inc in children.get(key, ()):
            walk(child, _chain_prefix(base, inc), seen)

    for child, inc in app_mounts:
        walk(child, inc, set())

    by_file: dict[str, dict[str, list[str]]] = defaultdict(dict)
    for (rel, var), prefixes in mounted.items():
        deduped: list[str] = []
        for prefix in prefixes:
            if prefix not in deduped:
                deduped.append(prefix)
        by_file[rel][var] = deduped
    return by_file


def extract_repo_metadata(
    repo: Path,
    files: list[str],
    roots: list[str],
    excludes: list[str] | None = None,
) -> dict[str, Any]:
    """Extract entries (api/page/call), DB tables, Java impl bridges, statuses, external hints.

    Returns a dictionary:
      entries: dict[file -> list[entry]]
      file_tables: dict[file -> dict[table -> sorted ops]]
      file_externals: dict[file -> list[str]]
      file_statuses: dict[file -> list[str]]
      java_impl_map: dict[interface_simple_or_fqn -> list[dict(file, class_name, fqn)]]
      java_mapper_xml_tables: dict[mapper_fqn_or_name -> dict[method_or_all -> dict[table -> ops]]]
      api_global_prefix: str
      depends_edges: list[tuple[source_file, handler, target_symbol]]
    """
    excludes = [p for p in (excludes or []) if p]
    entries: dict[str, list[dict[str, Any]]] = defaultdict(list)
    file_tables: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    file_externals: dict[str, set[str]] = defaultdict(set)
    file_statuses: dict[str, set[str]] = defaultdict(set)
    java_impl_map: dict[str, list[dict[str, str]]] = defaultdict(list)
    java_classes_by_file: dict[str, list[dict[str, str]]] = defaultdict(list)
    depends_edges: list[tuple[str, str, str]] = []
    api_global_prefix = ""

    # First pass: detect global FastAPI api_prefix (e.g., "/api/v1")
    for f in files:
        if f.endswith(("config.py", "settings.py", "main.py")):
            try:
                txt = (repo / f).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            m = PY_API_PREFIX_SETTING.search(txt)
            if m:
                api_global_prefix = m.group(1)
                break

    # Scan MyBatis Mapper XML files across repo (outside CODE_SUFFIX).
    # Honor --exclude and do not follow directory symlinks (rglob can loop).
    xml_tables_by_ns: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    xml_tables_by_method: dict[tuple[str, str], dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for rel, xml_path in _iter_suffix_files(repo, ".xml", excludes):
        if "mapper" not in rel.lower() and "dao" not in rel.lower():
            continue
        try:
            xtxt = xml_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        ns_m = XML_NAMESPACE.search(xtxt)
        if not ns_m:
            continue
        ns = ns_m.group(1)
        simple_ns = ns.rsplit(".", 1)[-1]
        for st_m in XML_STMT_BLOCK.finditer(xtxt):
            stmt_kind = st_m.group(1).lower()
            stmt_id = st_m.group(2)
            sql_body = re.sub(r"<[^>]+>", " ", st_m.group(3))
            tbls = extract_sql_tables(sql_body, strict_sql_context=False)
            for tbl, ops in tbls.items():
                op = "R" if stmt_kind == "select" else "W"
                xml_tables_by_ns[ns][tbl].add(op)
                xml_tables_by_ns[simple_ns][tbl].add(op)
                xml_tables_by_method[(simple_ns, stmt_id)][tbl].add(op)

    # include_router(prefix=...) mounts, keyed by the file that defines the router.
    py_router_mounts = _python_router_mounts(repo, files)

    primary_root = roots[0] if roots else ""

    for f in files:
        try:
            text = (repo / f).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        suffix = Path(f).suffix.lower()

        # External service hints
        for label, pat in EXTERNAL_HINT_PATTERNS:
            if pat.search(text):
                file_externals[f].add(label)

        # SQL / ORM tables
        if suffix in (".py", ".java", ".kt", ".go", ".ts", ".js", ".sql"):
            tbls = extract_sql_tables(text, strict_sql_context=(suffix != ".sql"), file_path=f)
            for tbl, ops in tbls.items():
                file_tables[f][tbl].update(ops)

        # Python extraction (real Python AST for 100% accuracy on nested decorators)
        if suffix == ".py":
            py_eps, py_deps, py_sts = _extract_python_ast_routes(
                text, f, api_global_prefix, py_router_mounts.get(f)
            )
            entries[f].extend(py_eps)
            depends_edges.extend(py_deps)
            file_statuses[f].update(py_sts)

        # Java / Kotlin extraction
        elif suffix in (".java", ".kt"):
            pkg_m = JAVA_PACKAGE.search(text)
            pkg = pkg_m.group(1) if pkg_m else ""
            tag_m = JAVA_TAG_ANNOT.search(text)
            tags = [tag_m.group(1)] if tag_m else []

            cls_prefix = ""
            cls_decl = JAVA_CLASS_DECL.search(text)
            if cls_decl:
                header = text[: cls_decl.start()]
                cm = JAVA_CLASS_MAPPING.search(header)
                if cm:
                    cls_prefix = cm.group(1)

                kind = cls_decl.group(1)
                cls_name = cls_decl.group(2)
                fqn = f"{pkg}.{cls_name}" if pkg else cls_name
                java_classes_by_file[f].append({"kind": kind, "name": cls_name, "fqn": fqn})

                if fqn in xml_tables_by_ns or cls_name in xml_tables_by_ns:
                    src_tbls = xml_tables_by_ns.get(fqn) or xml_tables_by_ns.get(cls_name) or {}
                    for tbl, ops in src_tbls.items():
                        file_tables[f][tbl].update(ops)

                impls = cls_decl.group(4) or ""
                if kind == "class" and impls:
                    for raw_iface in impls.split(","):
                        iface = re.sub(r"<[^>]+>", "", raw_iface).strip()
                        if iface:
                            java_impl_map[iface].append({"file": f, "class_name": cls_name, "fqn": fqn})
                if kind == "class" and cls_name.endswith("Impl"):
                    guessed_iface = cls_name[:-4]
                    for cand in (guessed_iface, "I" + guessed_iface):
                        if not any(x["file"] == f for x in java_impl_map[cand]):
                            java_impl_map[cand].append({"file": f, "class_name": cls_name, "fqn": fqn})

                entries[f].extend(_extract_java_routes(text, cls_decl.start(), cls_prefix, tags))

        # Go extraction
        elif suffix == ".go":
            for m in GO_ENDPOINT.finditer(text):
                entries[f].append(
                    {
                        "kind": "api",
                        "method": m.group(1).upper(),
                        "path": m.group(2),
                        "full_path": m.group(2),
                        "handler": m.group(3).rsplit(".", 1)[-1],
                        "summary": "",
                        "tags": [],
                        "line": line_no(text, m.start()),
                    }
                )

        # JS / TS backend & frontend extraction
        if suffix in (".js", ".ts", ".mjs", ".cjs"):
            for m in JS_ENDPOINT.finditer(text):
                entries[f].append(
                    {
                        "kind": "api",
                        "method": m.group(1).upper(),
                        "path": m.group(2),
                        "full_path": m.group(2),
                        "handler": m.group(3) or "",
                        "summary": "",
                        "tags": [],
                        "line": line_no(text, m.start()),
                    }
                )

        if suffix in (".js", ".ts", ".jsx", ".tsx", ".vue", ".svelte"):
            consts = dict(CONST_STR.findall(text))

            def resolve_tpl(url: str) -> str:
                return TEMPLATE_VAR.sub(lambda v: consts.get(v.group(1), v.group(0)), url)

            seen_call_pos: set[int] = set()
            for m in FRONT_CALL.finditer(text):
                seen_call_pos.add(m.start())
                url = resolve_tpl(m.group(2))
                if not url.startswith(("http://", "https://", "/", "${")):
                    continue
                entries[f].append(
                    {
                        "kind": "call",
                        "method": m.group(1).upper(),
                        "path": url,
                        "handler": _enclosing_js_function(text, m.start()),
                        "line": line_no(text, m.start()),
                    }
                )

            for m in FRONT_OBJ_CALL.finditer(text):
                if m.start() in seen_call_pos:
                    continue
                obj_body = m.group(1)
                um = FRONT_URL_FIELD.search(obj_body)
                if not um:
                    continue
                url = resolve_tpl(um.group(1))
                if not url.startswith(("http://", "https://", "/", "${")):
                    continue
                mm = FRONT_METHOD_FIELD.search(obj_body)
                entries[f].append(
                    {
                        "kind": "call",
                        "method": mm.group(1).upper() if mm else "",
                        "path": url,
                        "handler": _enclosing_js_function(text, m.start()),
                        "line": line_no(text, m.start()),
                    }
                )

        if suffix in (".js", ".ts", ".jsx", ".tsx") and ("router" in f.lower() or "routes" in f.lower()):
            page_entries = parse_frontend_routes(text, f, primary_root)
            for pe in page_entries:
                target = pe.pop("file")
                entries[target].append(pe)

    return {
        "entries": dict(entries),
        "file_tables": {f: {t: sorted(ops) for t, ops in tbls.items()} for f, tbls in file_tables.items()},
        "file_externals": {f: sorted(xs) for f, xs in file_externals.items()},
        "file_statuses": {f: sorted(xs) for f, xs in file_statuses.items()},
        "java_impl_map": dict(java_impl_map),
        "java_classes_by_file": dict(java_classes_by_file),
        "xml_tables_by_method": {f"{k[0]}::{k[1]}": {t: sorted(ops) for t, ops in v.items()} for k, v in xml_tables_by_method.items()},
        "api_global_prefix": api_global_prefix,
        "depends_edges": depends_edges,
    }
