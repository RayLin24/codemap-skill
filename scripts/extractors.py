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
    r"\b(?:api_prefix|api_v1_str|api_v2_str|root_path)\s*(?::\s*str)?\s*=\s*[\"'](/[^\"']+)[\"']",
    re.I,
)
PY_DEPENDS = re.compile(r"Depends\s*\(\s*([A-Za-z_][A-Za-z0-9_.]*)\s*\)")
PY_TABLE_DEFAULT = re.compile(
    r"\b(?:[a-z_]*table(?:_name)?|__tablename__|db_table)\s*(?::\s*str)?\s*=\s*[\"']([a-zA-Z][a-zA-Z0-9_]{2,60})[\"']"
)
PY_ORM_TABLE_ATTR = re.compile(
    r"\b(?:__tablename__|db_table)\s*(?::\s*str)?\s*=\s*[\"']([a-zA-Z][a-zA-Z0-9_]{2,60})[\"']"
)
PY_SA_TABLE = re.compile(
    r"\bTable\s*\(\s*[\"']([a-zA-Z][a-zA-Z0-9_]{2,60})[\"']\s*,"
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
JAVA_PACKAGE = re.compile(r"^\s*package\s+([a-zA-Z0-9_.]+)\s*;?", re.M)
JAVA_CLASS_DECL = re.compile(
    r"\b(?:(?:public|internal|protected|private|abstract|final|sealed|open|data)\s+)*"
    r"(class|interface|enum|record)\s+([A-Za-z_]\w*)"
    r"(?:\s*<[^>]+>)?(?:\s*\([^)]*\))?"
    r"(?:\s+extends\s+([A-Za-z0-9_.,\s<>]+?))?"
    r"(?:\s+implements\s+([A-Za-z0-9_.,\s<>]+?))?"
    r"(?:\s*:\s*([A-Za-z0-9_.,\s<>()]+?))?\s*\{",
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
TYPEORM_ENTITY = re.compile(
    r"@Entity\s*\(\s*(?:\{\s*[^}]*\bname\s*:\s*)?[\"'`]([a-zA-Z_][a-zA-Z0-9_]*)[\"'`]",
)
GO_GORM_TABLE = re.compile(
    r"func\s*\([^)]+\)\s*TableName\s*\(\s*\)\s*string\s*\{\s*return\s*\"([a-zA-Z_][a-zA-Z0-9_]*)\"",
    re.S,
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

# JS / TS / Vue / Express / Fastify / Hono / NestJS / Go regexes
JS_ENDPOINT = re.compile(
    r"\b(?:[A-Za-z_]\w*[Rr]outer|router|app|fastify|hono|server|r)\.(get|post|put|delete|patch|all)\s*\(\s*[\"'`]([^\"'`]+)[\"'`]\s*,\s*([A-Za-z0-9_$.]+)?",
)
JS_ROUTE_CHAIN = re.compile(
    r"\b(?:[A-Za-z_]\w*[Rr]outer|router|app)\.route\s*\(\s*[\"'`]([^\"'`]+)[\"'`]\s*\)((?:\s*\.(?:get|post|put|delete|patch|all)\s*\([^)]*\))+)",
    re.S,
)
JS_USE_MOUNT = re.compile(
    r"\b(?:app|router|server|fastify)\.(?:use|route)\s*\(\s*[\"'`]([^\"'`]+)[\"'`]\s*,\s*([A-Za-z_]\w*)",
)
NEST_CONTROLLER = re.compile(
    r"@Controller\s*\(\s*(?:\{\s*[^}]*\bpath\s*:\s*)?(?:[\"'`]([^\"'`]*)[\"'`])?[^)]*\)",
)
GO_GROUP = re.compile(
    r"\b([A-Za-z_]\w*)\s*:?=\s*([A-Za-z_]\w*)\.(?:Group|Route)\s*\(\s*\"([^\"]+)\"",
)
GO_ENDPOINT = re.compile(
    r"\b([A-Za-z_]\w*)\.(GET|POST|PUT|DELETE|PATCH|Get|Post|Put|Delete|Patch|HandleFunc|Handle)\s*\(\s*\"([^\"]+)\"\s*,\s*([A-Za-z0-9_.]+)",
)
FRONT_CALL = re.compile(
    r"\b(?:request|http|axios|service|api|instance|client|ky)\s*\.\s*(get|post|put|delete|patch)\s*"
    r"(?:<[^>]*>)?\s*\(\s*[\"'`]([^\"'`]+)[\"'`]",
)
FRONT_OBJ_CALL = re.compile(
    r"\b(?:request|http|axios|service|api|instance|client)\s*(?:<[^>]*>)?\s*\(\s*(\{)",
    re.S,
)
FRONT_FETCH_CALL = re.compile(
    r"(?:(?<![.\w])|\b(?:window|globalThis)\.)(?:fetch|\$fetch|useFetch)\s*\(\s*[\"'`]([^\"'`]+)[\"'`](?:\s*,\s*(\{))?",
    re.S,
)
FRONT_BASE_URL = re.compile(r"\bbaseURL\s*:\s*[\"'`]([^\"'`$]+)[\"'`]")
FRONT_URL_FIELD = re.compile(r"\burl\s*:\s*[\"'`]([^\"'`]+)[\"'`]")
FRONT_METHOD_FIELD = re.compile(r"\bmethod\s*:\s*[\"'`](get|post|put|delete|patch)[\"'`]", re.I)
CONST_STR = re.compile(
    r"\b(?:export\s+)?(?:const|let|var)\s+([A-Za-z_]\w*)\s*(?::\s*\w+)?\s*=\s*[\"'`]([^\"'`$]*)[\"'`]"
)
TEMPLATE_VAR = re.compile(r"\$\{([A-Za-z_]\w*)\}")
JS_FUNC_DEF = re.compile(
    r"(?:export\s+)?(?:async\s+)?(?:function\s+([A-Za-z_]\w*)|(?:const|let)\s+([A-Za-z_]\w*)\s*=\s*(?:async\s*)?\([^)]*\)\s*(?::[^=]+)?=>)",
)

# Modern JS/TS ORM table patterns (Prisma, Drizzle, Mongoose)
PRISMA_CALL = re.compile(
    r"\bprisma\.([a-zA-Z_][a-zA-Z0-9_]*)\.(findMany|findUnique|findFirst|findUniqueOrThrow|findFirstOrThrow|count|aggregate|groupBy|create|createMany|update|updateMany|upsert|delete|deleteMany)\s*\(",
)
DRIZZLE_TABLE = re.compile(
    r"\b(?:pgTable|mysqlTable|sqliteTable)\s*\(\s*[\"'`]([a-zA-Z_][a-zA-Z0-9_]*)[\"'`]",
)
MONGOOSE_MODEL = re.compile(
    r"(?:\bmongoose\.model\s*(?:<[^>]*>)?\s*\(\s*[\"'`]([a-zA-Z_][a-zA-Z0-9_]*)[\"'`](?:\s*,\s*[^,\)]+\s*,\s*[\"'`]([a-zA-Z_][a-zA-Z0-9_]*)[\"'`])?|\bcollection\s*:\s*[\"'`]([a-zA-Z_][a-zA-Z0-9_]*)[\"'`])",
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
    ("gRPC远程调用", re.compile(r"\b(grpc\.|@GrpcService|@GrpcClient|grpcio|ManagedChannel)\b")),
    ("GraphQL接口", re.compile(r"\b(ApolloClient|GraphQLModule|@Resolver|strawberry\.type|graphene\.)\b")),
    ("WebSocket/实时推送", re.compile(r"\b(EventSource|SocketIO|socket\.io|WebSocketServer|@WebSocketGateway)\b")),
    ("邮件/短信通知", re.compile(r"\b(nodemailer|smtplib|twilio|JavaMailSender|SendGrid|aliyun\.sms)\b", re.I)),
    ("支付网关", re.compile(r"\b(stripe\.|alipay|wechatpay|wxpay|paypal)\b", re.I)),
    ("搜索引擎/文档库", re.compile(r"\b(elasticsearch|opensearch|clickhouse|pymongo|MongoTemplate|mongoose\.)\b", re.I)),
]


def line_no(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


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
        k in low_fp for k in ("repo", "dao", "mapper", "model", "entity", "db/", "database", "sql", "store", "orm")
    )
    if is_repo_or_model or not file_path:
        for m in PY_TABLE_DEFAULT.finditer(text):
            tbl = m.group(1)
            if _is_valid_table(tbl):
                tables[tbl].add("R")
                tables[tbl].add("W")

    for pat in (PY_ORM_TABLE_ATTR, PY_SA_TABLE, JAVA_TABLE_ANNOT, TYPEORM_ENTITY, GO_GORM_TABLE, DRIZZLE_TABLE):
        for m in pat.finditer(text):
            tbl = m.group(1)
            if _is_valid_table(tbl):
                tables[tbl].add("R")
                tables[tbl].add("W")

    for m in PRISMA_CALL.finditer(text):
        tbl = re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", m.group(1)).lower()
        op_name = m.group(2)
        if _is_valid_table(tbl):
            if op_name.startswith(("find", "count", "aggregate", "groupBy")):
                tables[tbl].add("R")
            else:
                tables[tbl].add("W")

    for m in MONGOOSE_MODEL.finditer(text):
        raw_tbl = m.group(2) or m.group(3) or m.group(1) or ""
        tbl = re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", raw_tbl).lower()
        if _is_valid_table(tbl):
            tables[tbl].add("R")
            tables[tbl].add("W")

    # 2. SQL DML extraction: require authentic SQL clause structure (prevents matching English docstrings or `from x import y`)
    if strict_sql_context:
        # Match actual string literals (Python/JS/TS/Java) rather than raw code or imports
        str_lits = re.findall(r"(?:\"\"\"|''')([\s\S]{10,3000}?)(?:\"\"\"|''')", text)
        str_lits += re.findall(r"`([^`]{12,3000})`", text)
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


def _resolve_route_import(target: str, router_file: str, source_root: str) -> str:
    """Resolve '@/...' or relative './'/'../' route imports to clean posix paths."""
    raw = (target or "").replace("\\", "/")
    if raw.startswith("@/"):
        rest = raw[2:]
        joined = f"{source_root}/{rest}" if source_root else rest
        return posixpath.normpath(joined)
    if raw.startswith("./") or raw.startswith("../"):
        rel_dir = posixpath.dirname(router_file.replace("\\", "/"))
        return posixpath.normpath(posixpath.join(rel_dir, raw))
    return raw


def _collect_js_imports(clean: str) -> dict[str, str]:
    """Map imported/lazy-loaded JS/TS component identifiers to their module specifier."""
    imports: dict[str, str] = {}
    for m in re.finditer(r"\bimport\s+([A-Za-z_]\w*)\s+from\s+[\"']([^\"']+)[\"']", clean):
        imports[m.group(1)] = m.group(2)
    for m in re.finditer(r"\bimport\s+\{([^}]+)\}\s+from\s+[\"']([^\"']+)[\"']", clean):
        spec = m.group(2)
        for part in m.group(1).split(","):
            seg = part.strip()
            if not seg:
                continue
            as_m = re.match(r"[A-Za-z_]\w*\s+as\s+([A-Za-z_]\w*)$", seg)
            ident = as_m.group(1) if as_m else seg.split()[0]
            if re.match(r"^[A-Za-z_]\w*$", ident):
                imports[ident] = spec
    for m in re.finditer(
        r"\b(?:const|let|var)\s+([A-Za-z_]\w*)\s*=\s*(?:(?:React\.)?lazy\s*\(\s*)?\(\s*\)\s*=>\s*import\s*\(\s*[\"']([^\"']+)[\"']\s*\)",
        clean,
    ):
        imports[m.group(1)] = m.group(2)
    return imports


def parse_frontend_routes(
    text: str,
    router_file: str,
    source_root: str,
) -> list[dict[str, Any]]:
    """Recursively parse nested Vue Router / React Router route objects and JSX <Route> trees."""
    clean = _strip_js_comments(text)
    static_imports = _collect_js_imports(clean)
    results: list[dict[str, Any]] = []
    seen_entries: set[tuple[str, str, int]] = set()

    def record_page(
        full_path: str,
        raw_path: str,
        title: str,
        group_title: str,
        menu_code: str,
        hidden: bool,
        raw_target: str,
        pos: int,
    ) -> None:
        target = _resolve_route_import(raw_target, router_file, source_root)
        ln = line_no(text, pos)
        sig = (full_path, target, ln)
        if sig in seen_entries:
            return
        seen_entries.add(sig)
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
                "router": f"{router_file}:{ln}",
                "line": ln,
            }
        )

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

    def resolve_own_target(own_text: str) -> str:
        imp_m = re.search(r"import\s*\(\s*[\"']([^\"']+)[\"']\s*\)", own_text)
        if imp_m:
            return imp_m.group(1)
        comp_m = re.search(r"\b(?:component|Component)\s*:\s*([A-Z][A-Za-z0-9_]*)\b", own_text)
        if comp_m and comp_m.group(1) in static_imports:
            return static_imports[comp_m.group(1)]
        elem_m = re.search(r"\belement\s*:\s*<\s*([A-Z][A-Za-z0-9_]*)\b", own_text)
        if elem_m and elem_m.group(1) in static_imports:
            return static_imports[elem_m.group(1)]
        return ""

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

        raw_target = resolve_own_target(own_text)
        if raw_target:
            record_page(full_path, raw_path, title, group_title, menu_code, hidden, raw_target, abs_start)

        next_group = title if (child_objs and title and not group_title) else group_title
        for c_start, _c_end, c_text in child_objs:
            walk_object(c_text, abs_start + c_start, full_path, next_group)

    # Scan route arrays assigned to routes/menuRoutes/constantRoutes/asyncRoutes/createRouter
    # Note: allow TypeScript array type annotations like `menuRoutes: RouteRecordRaw[] = [`
    array_anchors = list(
        re.finditer(
            r"(?:\b(?:routes|menuRoutes|constantRoutes|asyncRoutes|publicRoutes|appRoutes|childRoutes)\b[^=\n]*=\s*\[|"
            r"\broutes\s*:\s*\[|"
            r"export\s+default\s*\[|"
            r"\b(?:createBrowserRouter|createHashRouter|createMemoryRouter|useRoutes)\s*\(\s*\[)",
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

    # Also scan React Router JSX <Route path="..." element={<Comp />} /> trees
    if "<Route" in clean:
        jsx_stack: list[str] = [""]
        tag_re = re.compile(r"</Route\s*>|<Route\b((?:[^<>\"']|\"[^\"]*\"|'[^']*'|<[^>]*>)*?)(/?)>", re.S)
        for m in tag_re.finditer(clean):
            if m.group(0).startswith("</"):
                if len(jsx_stack) > 1:
                    jsx_stack.pop()
                continue
            attrs = m.group(1) or ""
            self_closing = bool(m.group(2))
            p_m = re.search(r"\bpath\s*=\s*[\"']([^\"']*)[\"']", attrs)
            raw_path = p_m.group(1) if p_m else ""
            full_path = join_url_path(jsx_stack[-1], raw_path) if (p_m is not None) else jsx_stack[-1]
            comp_name = ""
            el_m = re.search(r"\belement\s*=\s*\{\s*<\s*([A-Z][A-Za-z0-9_]*)\b", attrs)
            if el_m:
                comp_name = el_m.group(1)
            else:
                cm = re.search(r"\b(?:component|Component)\s*=\s*\{\s*([A-Z][A-Za-z0-9_]*)\s*\}", attrs)
                if cm:
                    comp_name = cm.group(1)
            if comp_name and comp_name in static_imports:
                record_page(full_path, raw_path, comp_name, "", "", False, static_imports[comp_name], m.start())
            if not self_closing:
                jsx_stack.append(full_path)

    return results


def _const_str(node: ast.AST | None) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return ""


def _const_str_list(node: ast.AST | None) -> list[str]:
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return [s for el in node.elts if (s := _const_str(el))]
    return []


def _extract_depends_calls(expr: ast.AST | None) -> list[str]:
    if expr is None:
        return []
    found: list[str] = []
    for sub in ast.walk(expr):
        if isinstance(sub, ast.Call):
            sfn = sub.func
            sname = sfn.id if isinstance(sfn, ast.Name) else (sfn.attr if isinstance(sfn, ast.Attribute) else "")
            if sname == "Depends" and sub.args:
                arg0 = sub.args[0]
                dep_t = arg0.id if isinstance(arg0, ast.Name) else (arg0.attr if isinstance(arg0, ast.Attribute) else "")
                if dep_t and dep_t not in found:
                    found.append(dep_t)
    return found


def _extract_literal_strs(node: ast.AST | None) -> list[str]:
    if not isinstance(node, ast.Subscript):
        return []
    base = node.value
    bname = base.id if isinstance(base, ast.Name) else (base.attr if isinstance(base, ast.Attribute) else "")
    if bname != "Literal":
        return []
    sl = node.slice
    elts = sl.elts if isinstance(sl, ast.Tuple) else [sl]
    return [s for el in elts if (s := _const_str(el)) and len(s) <= 40]


def _expr_handler_name(node: ast.AST | None) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Call):
        # e.g. OrderView.as_view() -> OrderView
        fn = node.func
        if isinstance(fn, ast.Attribute) and fn.attr == "as_view":
            return _expr_handler_name(fn.value)
        return _expr_handler_name(fn)
    return ""


def _extract_python_ast_routes(
    text: str,
    rel_file: str,
    api_global_prefix: str,
    mount_prefix: str = "",
) -> tuple[list[dict[str, Any]], list[tuple[str, str, str]], set[str]]:
    """Use Python's real AST parser to extract FastAPI/Flask/Django routes, Depends(), and statuses."""
    found_entries: list[dict[str, Any]] = []
    found_depends: list[tuple[str, str, str]] = []
    found_statuses: set[str] = set()
    try:
        tree = ast.parse(text, filename=rel_file)
    except SyntaxError:
        return found_entries, found_depends, found_statuses

    # 1. Discover APIRouter / Blueprint / FastAPI variables: var -> (prefix, tags)
    routers: dict[str, tuple[str, list[str]]] = {}
    default_prefix = ""
    default_tags: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            fn = node.value.func
            fn_name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
            if fn_name in ("APIRouter", "Blueprint", "FastAPI"):
                pfx = ""
                tags: list[str] = []
                if fn_name == "APIRouter" and node.value.args:
                    cand = _const_str(node.value.args[0])
                    if cand.startswith("/"):
                        pfx = cand
                for kw in node.value.keywords:
                    if kw.arg in ("prefix", "url_prefix", "root_path"):
                        pfx = _const_str(kw.value) or pfx
                    elif kw.arg == "tags":
                        tags = _const_str_list(kw.value)
                if not default_prefix and pfx:
                    default_prefix = pfx
                if not default_tags and tags:
                    default_tags = tags
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name):
                        routers[tgt.id] = (pfx, tags)

        # Extract Enum status values, STATUS_* constants (Assign & AnnAssign), and Literal[...] aliases
        if isinstance(node, ast.Assign):
            val_str = _const_str(node.value)
            lit_vals = _extract_literal_strs(node.value)
            for tgt in node.targets:
                if isinstance(tgt, ast.Name):
                    if val_str and len(val_str) <= 40 and (tgt.id.startswith("STATUS_") or tgt.id.endswith("_STATUS")):
                        found_statuses.add(val_str)
                    if lit_vals and re.search(r"(?:Status|State|Stage|Step|Phase)", tgt.id, re.I):
                        found_statuses.update(lit_vals)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            val_str = _const_str(node.value)
            if val_str and len(val_str) <= 40 and (node.target.id.startswith("STATUS_") or node.target.id.endswith("_STATUS")):
                found_statuses.add(val_str)
            lit_vals = _extract_literal_strs(node.value) or _extract_literal_strs(node.annotation)
            if lit_vals and re.search(r"(?:Status|State|Stage|Step|Phase)", node.target.id, re.I):
                found_statuses.update(lit_vals)
        elif isinstance(node, ast.ClassDef) and re.search(r"(?:Status|State|Stage|Step|Phase)", node.name):
            for item in node.body:
                if isinstance(item, ast.Assign):
                    val_str = _const_str(item.value)
                    if val_str and len(val_str) <= 40:
                        found_statuses.add(val_str)
                elif isinstance(item, ast.AnnAssign):
                    val_str = _const_str(item.value)
                    if val_str and len(val_str) <= 40:
                        found_statuses.add(val_str)

    def _emit_py_endpoint(
        obj_name: str,
        methods: list[str],
        sub_path: str,
        handler: str,
        summary: str,
        ep_tags: list[str],
        lineno: int,
    ) -> None:
        pfx, r_tags = routers.get(obj_name, (default_prefix, default_tags))
        ep_path = join_url_path(pfx, sub_path)
        mounted_path = join_url_path(mount_prefix, ep_path) if mount_prefix else ep_path
        full_path = join_url_path(api_global_prefix, mounted_path) if api_global_prefix else mounted_path
        for m in methods:
            found_entries.append(
                {
                    "kind": "api",
                    "method": m,
                    "path": ep_path,
                    "full_path": full_path,
                    "handler": handler,
                    "summary": summary,
                    "tags": ep_tags or r_tags,
                    "line": lineno,
                }
            )

    # 2. Extract decorated route handlers
    HTTP_METHODS = {"get", "post", "put", "delete", "patch", "websocket", "route", "api_route"}
    VALID_HTTP = {"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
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
                explicit_methods: list[str] = []
                for kw in dec.keywords:
                    if kw.arg == "path" and not sub_path:
                        sub_path = _const_str(kw.value)
                    elif kw.arg == "summary":
                        summary = _const_str(kw.value)
                    elif kw.arg == "tags":
                        ep_tags = _const_str_list(kw.value)
                    elif kw.arg == "methods":
                        explicit_methods = [m.upper() for m in _const_str_list(kw.value) if m.upper() in VALID_HTTP]
                    elif kw.arg == "dependencies":
                        for dep_t in _extract_depends_calls(kw.value):
                            found_depends.append((rel_file, node.name, dep_t))
                # Check defaults AND Annotated[...] type annotations for Depends(...)
                for dflt in list(node.args.defaults) + [d for d in node.args.kw_defaults if d is not None]:
                    for dep_t in _extract_depends_calls(dflt):
                        found_depends.append((rel_file, node.name, dep_t))
                for arg_node in list(node.args.posonlyargs) + list(node.args.args) + list(node.args.kwonlyargs):
                    for dep_t in _extract_depends_calls(arg_node.annotation):
                        found_depends.append((rel_file, node.name, dep_t))

                if meth in ("route", "api_route"):
                    methods = explicit_methods or ["ANY"]
                else:
                    methods = [meth.upper()]
                _emit_py_endpoint(obj_name, methods, sub_path, node.name, summary, ep_tags, dec.lineno)

        # 3. Imperative router.add_api_route("/x", handler, methods=["POST"]) & app.add_url_rule(...)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            attr = node.func.attr
            if attr in ("add_api_route", "add_url_rule"):
                obj_name = node.func.value.id if isinstance(node.func.value, ast.Name) else ""
                sub_path = _const_str(node.args[0]) if node.args else ""
                handler = _expr_handler_name(node.args[1]) if len(node.args) >= 2 else ""
                explicit_methods = []
                summary = ""
                ep_tags = []
                for kw in node.keywords:
                    if kw.arg in ("path", "rule") and not sub_path:
                        sub_path = _const_str(kw.value)
                    elif kw.arg in ("endpoint", "view_func") and not handler:
                        handler = _expr_handler_name(kw.value)
                    elif kw.arg == "methods":
                        explicit_methods = [m.upper() for m in _const_str_list(kw.value) if m.upper() in VALID_HTTP]
                    elif kw.arg == "summary":
                        summary = _const_str(kw.value)
                    elif kw.arg == "tags":
                        ep_tags = _const_str_list(kw.value)
                if sub_path:
                    _emit_py_endpoint(obj_name, explicit_methods or ["ANY"], sub_path, handler, summary, ep_tags, node.lineno)

        # 4. Django urlpatterns = [path("orders/<int:id>/", views.order_detail), re_path(...)]
        elif isinstance(node, ast.Assign):
            is_urlpatterns = any(isinstance(t, ast.Name) and t.id == "urlpatterns" for t in node.targets)
            if is_urlpatterns and isinstance(node.value, (ast.List, ast.Tuple)):
                for elt in node.value.elts:
                    if not isinstance(elt, ast.Call):
                        continue
                    fn = elt.func
                    fname = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
                    if fname not in ("path", "re_path", "url") or len(elt.args) < 2:
                        continue
                    raw_route = _const_str(elt.args[0])
                    if raw_route is None:
                        continue
                    # Skip include(...) mounts (those are prefixes, not leaf views)
                    if isinstance(elt.args[1], ast.Call) and _expr_handler_name(elt.args[1].func) == "include":
                        continue
                    route_clean = raw_route.lstrip("^").rstrip("$")
                    handler = _expr_handler_name(elt.args[1])
                    ep_path = "/" + route_clean.lstrip("/") if route_clean else "/"
                    mounted_path = join_url_path(mount_prefix, ep_path) if mount_prefix else ep_path
                    full_path = join_url_path(api_global_prefix, mounted_path) if api_global_prefix else mounted_path
                    found_entries.append(
                        {
                            "kind": "api",
                            "method": "ANY",
                            "path": ep_path,
                            "full_path": full_path,
                            "handler": handler,
                            "summary": "",
                            "tags": [],
                            "line": elt.lineno,
                        }
                    )

    return found_entries, found_depends, found_statuses


def _collect_py_router_mounts(repo: Path, files: list[str]) -> dict[str, str]:
    """Scan Python entrypoint/router files for include_router(r, prefix=...) and Django include(...) mounts."""
    mounts: dict[str, str] = {}
    mount_names = ("main.py", "app.py", "router.py", "api.py", "urls.py", "endpoints.py", "server.py", "__init__.py")
    for f in files:
        if not f.endswith(".py"):
            continue
        if not (Path(f).name in mount_names or "routes/" in f or "routers/" in f):
            continue
        try:
            txt = (repo / f).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "include_router" not in txt and "include(" not in txt:
            continue
        try:
            tree = ast.parse(txt, filename=f)
        except SyntaxError:
            continue

        # Map local import alias -> module stem / dotted path
        alias_to_mod: dict[str, str] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                mod = (node.module or "").strip(".")
                for alias in node.names:
                    local = alias.asname or alias.name
                    if mod and alias.name in ("router", "api_router", "bp", "blueprint"):
                        alias_to_mod[local] = mod.rsplit(".", 1)[-1]
                    elif mod:
                        alias_to_mod[local] = f"{mod}.{alias.name}"
                    else:
                        alias_to_mod[local] = alias.name
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    local = alias.asname or alias.name.split(".")[0]
                    alias_to_mod[local] = alias.name

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            fname = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
            if fname == "include_router" and node.args:
                pfx = ""
                for kw in node.keywords:
                    if kw.arg == "prefix":
                        pfx = _const_str(kw.value)
                if not pfx:
                    continue
                arg0 = node.args[0]
                if isinstance(arg0, ast.Attribute) and isinstance(arg0.value, ast.Name):
                    base_alias = arg0.value.id
                    resolved = alias_to_mod.get(base_alias, base_alias)
                    stem = resolved.rsplit(".", 1)[-1]
                    mounts[stem] = pfx
                    mounts[resolved.replace(".", "/")] = pfx
                elif isinstance(arg0, ast.Name):
                    resolved = alias_to_mod.get(arg0.id, arg0.id)
                    stem = resolved.rsplit(".", 1)[-1]
                    mounts[stem] = pfx
                    mounts[resolved.replace(".", "/")] = pfx
            elif fname in ("path", "re_path") and len(node.args) >= 2:
                raw_pfx = _const_str(node.args[0]).lstrip("^").rstrip("$")
                if raw_pfx and isinstance(node.args[1], ast.Call) and _expr_handler_name(node.args[1].func) == "include":
                    inc_args = node.args[1].args
                    if inc_args:
                        mod_str = _const_str(inc_args[0])
                        if mod_str:
                            clean_pfx = "/" + raw_pfx.strip("/")
                            mounts[mod_str.replace(".", "/")] = clean_pfx
                            mounts[mod_str.rsplit(".", 1)[-1]] = clean_pfx
    return mounts


def _extract_java_routes(
    text: str,
    body_offset: int,
    cls_prefix: str,
    tags: list[str],
    *,
    body_end: int | None = None,
    is_kotlin: bool = False,
) -> list[dict[str, Any]]:
    """Brace/paren-aware extractor for Spring Boot & JAX-RS routes (Java & Kotlin)."""
    found: list[dict[str, Any]] = []
    body = text[body_offset:body_end]

    def _find_handler(tail: str) -> str:
        if is_kotlin:
            km = re.search(
                r"(?:(?:public|internal|protected|private|override|open|final|suspend)\s+)*fun\s+(?:<[^>]+>\s+)?([A-Za-z_]\w*)\s*\(",
                tail,
            )
            if km:
                return km.group(1)
        cleaned_tail = re.sub(r"@[A-Za-z_]\w*(?:\s*\([^)]*\))?", " ", tail)
        hm = re.search(
            r"(?:(?:public|protected|private|static|final|synchronized)\s+)*(?:<[^>]+>\s+)?[A-Za-z_][A-Za-z0-9_<>,\s\[\]?]*\s+([a-zA-Z_]\w*)\s*\(",
            cleaned_tail,
        )
        if hm and hm.group(1) not in {"if", "for", "while", "switch", "catch", "new", "return"}:
            return hm.group(1)
        return ""

    # 1. Spring @GetMapping / @PostMapping / ... / @RequestMapping
    pat = re.compile(r"@(Get|Post|Put|Delete|Patch|Request)Mapping\b")
    for m in pat.finditer(body):
        raw_m = m.group(1).upper()
        methods: list[str] = ["ANY"] if raw_m == "REQUEST" else [raw_m]
        sub_paths: list[str] = [""]
        pos = m.end()
        ws_pos = pos
        while ws_pos < len(body) and body[ws_pos].isspace():
            ws_pos += 1
        if ws_pos < len(body) and body[ws_pos] == "(":
            close_p = _find_matching(body, ws_pos, "(", ")")
            if close_p != -1:
                arg_str = body[ws_pos + 1 : close_p]
                # Multi-path array: @GetMapping({"/a", "/b"}) or path = {"/a", "/b"}
                arr_m = re.search(r"(?:(?:value|path)\s*=\s*)?\{([^{}]*)\}", arg_str)
                if arr_m and '"' in arr_m.group(1):
                    extracted_paths = re.findall(r"\"([^\"]*)\"", arr_m.group(1))
                    if extracted_paths:
                        sub_paths = extracted_paths
                else:
                    pm = re.search(r"(?:(?:value|path)\s*=\s*)?\"([^\"]*)\"", arg_str)
                    if pm:
                        sub_paths = [pm.group(1)]
                if raw_m == "REQUEST":
                    rms = re.findall(r"\bRequestMethod\.(GET|POST|PUT|DELETE|PATCH)\b", arg_str)
                    if rms:
                        methods = list(dict.fromkeys(rms))
                pos = close_p + 1
        handler = _find_handler(body[pos : pos + 600])
        pre_win = body[max(0, m.start() - 300) : m.start()]
        op_m = JAVA_OP_ANNOT.search(pre_win)
        summary = op_m.group(1) if op_m else ""
        ln = line_no(text, body_offset + m.start())
        for meth in methods:
            for sp in sub_paths:
                ep_path = join_url_path(cls_prefix, sp)
                found.append(
                    {
                        "kind": "api",
                        "method": meth,
                        "path": ep_path,
                        "full_path": ep_path,
                        "handler": handler,
                        "summary": summary,
                        "tags": tags,
                        "line": ln,
                    }
                )

    # 2. JAX-RS / Jakarta RS: @GET/@POST/@PUT/@DELETE/@PATCH with optional adjacent @Path("...")
    jax_pat = re.compile(r"@(GET|POST|PUT|DELETE|PATCH)\b")
    for m in jax_pat.finditer(body):
        meth = m.group(1).upper()
        win_start = max(0, m.start() - 200)
        win_end = min(len(body), m.end() + 200)
        near = body[win_start:win_end]
        pm = re.search(r"@Path\s*\(\s*\"([^\"]*)\"\s*\)", near)
        sub_path = pm.group(1) if pm else ""
        handler = _find_handler(body[m.end() : m.end() + 600])
        ep_path = join_url_path(cls_prefix, sub_path)
        found.append(
            {
                "kind": "api",
                "method": meth,
                "path": ep_path,
                "full_path": ep_path,
                "handler": handler,
                "summary": "",
                "tags": tags,
                "line": line_no(text, body_offset + m.start()),
            }
        )
    return found


def _extract_java_statuses(text: str) -> set[str]:
    """Extract Java/Kotlin enum values from *Status/*State/*Stage/*Step/*Phase enums."""
    out: set[str] = set()
    enum_re = re.compile(
        r"\benum\s+(?:class\s+)?(\w*(?:Status|State|Stage|Step|Phase)\w*)[^{]*\{",
        re.I,
    )
    for m in enum_re.finditer(text):
        brace = m.end() - 1
        end = _find_matching(text, brace, "{", "}")
        if end == -1:
            continue
        body = text[brace + 1 : end].split(";", 1)[0]
        for raw_item in body.split(","):
            tok = re.sub(r"//[^\n]*|/\*[\s\S]*?\*/|@\w+(?:\([^)]*\))?", " ", raw_item).strip()
            cm = re.match(r"^([A-Z][A-Z0-9_]{1,39})\b", tok)
            if cm:
                out.add(cm.group(1))
    return out


def _extract_ts_statuses(text: str) -> set[str]:
    """Extract TypeScript/JavaScript enum & `as const` status values."""
    out: set[str] = set()
    clean = _strip_js_comments(text)
    for m in re.finditer(r"\benum\s+(\w*(?:Status|State|Stage|Step|Phase)\w*)\s*\{", clean, re.I):
        end = _find_matching(clean, m.end() - 1, "{", "}")
        if end == -1:
            continue
        body = clean[m.end() : end]
        for item in body.split(","):
            seg = item.strip()
            if not seg:
                continue
            vm = re.search(r"=\s*[\"'`]([^\"'`]{1,40})[\"'`]", seg)
            if vm:
                out.add(vm.group(1))
            else:
                km = re.match(r"^([A-Za-z_][A-Za-z0-9_]{1,39})\b", seg)
                if km:
                    out.add(km.group(1))
    for m in re.finditer(
        r"\b(?:export\s+)?const\s+(\w*(?:STATUS|STATE|STAGE|STEP|PHASE)\w*)\s*=\s*\{",
        clean,
        re.I,
    ):
        end = _find_matching(clean, m.end() - 1, "{", "}")
        if end == -1:
            continue
        tail = clean[end + 1 : end + 30]
        body = clean[m.end() : end]
        if "as const" in tail or m.group(1).isupper():
            for vm in re.finditer(r":\s*[\"'`]([^\"'`]{1,40})[\"'`]", body):
                out.add(vm.group(1))
    return out


def _extract_nextjs_routes(rel_file: str, text: str) -> list[dict[str, Any]]:
    """Extract Next.js App Router (`app/api/**/route.ts`) and Pages Router (`pages/api/**/*.ts`) APIs."""
    norm = rel_file.replace("\\", "/")
    found: list[dict[str, Any]] = []

    def _norm_next_seg(seg: str) -> str:
        if seg.startswith("[...") and seg.endswith("]"):
            return "*" + seg[4:-1]
        if seg.startswith("[[...") and seg.endswith("]]"):
            return "*" + seg[5:-2]
        if seg.startswith("[") and seg.endswith("]"):
            return ":" + seg[1:-1]
        return seg

    app_m = re.search(r"(?:^|/)app/(api(?:/.*)?)/route\.(?:ts|tsx|js|jsx|mjs)$", norm)
    if app_m:
        parts = [_norm_next_seg(s) for s in app_m.group(1).split("/") if s and not (s.startswith("(") and s.endswith(")"))]
        ep_path = "/" + "/".join(parts)
        meth_re = re.compile(
            r"\bexport\s+(?:async\s+function|const|let|var)\s+(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\b"
        )
        for mm in meth_re.finditer(text):
            meth = mm.group(1).upper()
            found.append(
                {
                    "kind": "api",
                    "method": meth,
                    "path": ep_path,
                    "full_path": ep_path,
                    "handler": meth,
                    "summary": "",
                    "tags": [],
                    "line": line_no(text, mm.start()),
                }
            )
        return found

    pages_m = re.search(r"(?:^|/)pages/(api(?:/.*)?)\.(?:ts|tsx|js|jsx|mjs)$", norm)
    if pages_m:
        raw_parts = pages_m.group(1).split("/")
        if raw_parts and raw_parts[-1] == "index":
            raw_parts = raw_parts[:-1]
        parts = [_norm_next_seg(s) for s in raw_parts if s]
        ep_path = "/" + "/".join(parts)
        dm = re.search(r"\bexport\s+default\s+(?:async\s+)?(?:function\s+([A-Za-z_]\w*))?", text)
        if dm:
            found.append(
                {
                    "kind": "api",
                    "method": "ANY",
                    "path": ep_path,
                    "full_path": ep_path,
                    "handler": dm.group(1) or "handler",
                    "summary": "",
                    "tags": [],
                    "line": line_no(text, dm.start()),
                }
            )
    return found


def _extract_go_routes(text: str) -> list[dict[str, Any]]:
    """Extract Go Gin/Echo/Fiber/Chi/net-http routes with Group() and Chi Route() prefix resolution."""
    group_prefixes: dict[str, str] = {}
    for gm in GO_GROUP.finditer(text):
        var_name, parent_var, pfx = gm.group(1), gm.group(2), gm.group(3)
        parent_pfx = group_prefixes.get(parent_var, "")
        group_prefixes[var_name] = join_url_path(parent_pfx, pfx)

    # Track Chi callback route blocks: r.Route("/admin", func(sub chi.Router) { ... })
    route_blocks: list[tuple[int, int, str]] = []
    for rm in re.finditer(r"\b([A-Za-z_]\w*)\.Route\s*\(\s*\"([^\"]+)\"\s*,\s*func\s*\([^)]*\)\s*\{", text):
        brace_open = rm.end() - 1
        brace_close = _find_matching(text, brace_open, "{", "}")
        if brace_close != -1:
            parent_pfx = group_prefixes.get(rm.group(1), "")
            route_blocks.append((brace_open, brace_close, join_url_path(parent_pfx, rm.group(2))))

    found: list[dict[str, Any]] = []
    for m in GO_ENDPOINT.finditer(text):
        obj_name, raw_method, raw_path, raw_handler = m.group(1), m.group(2), m.group(3), m.group(4)
        meth = "ANY" if raw_method in ("Handle", "HandleFunc") else raw_method.upper()
        pfx = group_prefixes.get(obj_name, "")
        for b_start, b_end, b_pfx in route_blocks:
            if b_start < m.start() < b_end:
                pfx = join_url_path(b_pfx, pfx) if pfx else b_pfx
        ep_path = join_url_path(pfx, raw_path) if pfx else raw_path
        found.append(
            {
                "kind": "api",
                "method": meth,
                "path": raw_path,
                "full_path": ep_path,
                "handler": raw_handler.rsplit(".", 1)[-1],
                "summary": "",
                "tags": [],
                "line": line_no(text, m.start()),
            }
        )
    return found


def _collect_js_router_mounts(repo: Path, files: list[str]) -> dict[str, str]:
    """Scan JS/TS server entrypoints for app.use('/api/v1/orders', ordersRouter) mounts."""
    mounts: dict[str, str] = {}
    for f in files:
        if not f.endswith((".js", ".ts", ".mjs", ".cjs")):
            continue
        try:
            txt = (repo / f).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if ".use(" not in txt and ".route(" not in txt:
            continue
        clean = _strip_js_comments(txt)
        imports = _collect_js_imports(clean)
        for rm in re.finditer(r"\b(?:const|let|var)\s+([A-Za-z_]\w*)\s*=\s*require\s*\(\s*[\"']([^\"']+)[\"']\s*\)", clean):
            imports[rm.group(1)] = rm.group(2)
        for um in JS_USE_MOUNT.finditer(clean):
            pfx, target_var = um.group(1), um.group(2)
            if not pfx.startswith("/"):
                continue
            spec = imports.get(target_var)
            if spec:
                resolved = _resolve_route_import(spec, f, "")
                no_ext = re.sub(r"\.(?:js|ts|mjs|cjs)$", "", resolved)
                mounts[no_ext] = pfx
                mounts[Path(no_ext).stem] = pfx
            mounts[target_var] = pfx
    return mounts


def _extract_nestjs_routes(text: str) -> list[dict[str, Any]]:
    """Extract NestJS @Controller(...) + @Get/@Post/@Put/@Delete/@Patch/@All routes."""
    if "@Controller" not in text:
        return []
    clean = _strip_js_comments(text)
    found: list[dict[str, Any]] = []
    ctrl_matches = list(NEST_CONTROLLER.finditer(clean))
    method_pat = re.compile(
        r"@(Get|Post|Put|Delete|Patch|All)\s*\(\s*(?:[\"'`]([^\"'`]*)[\"'`])?\s*\)",
    )
    for idx, cm in enumerate(ctrl_matches):
        ctrl_prefix = cm.group(1) or ""
        start = cm.end()
        end = ctrl_matches[idx + 1].start() if idx + 1 < len(ctrl_matches) else len(clean)
        segment = clean[start:end]
        for mm in method_pat.finditer(segment):
            raw_m = mm.group(1).upper()
            method = "ANY" if raw_m == "ALL" else raw_m
            sub_path = mm.group(2) or ""
            tail = segment[mm.end() : mm.end() + 400]
            # Strip stacked decorators before the method declaration
            tail_clean = re.sub(r"@[A-Za-z_]\w*(?:\s*\([^)]*\))?", " ", tail)
            hm = re.search(r"(?:(?:public|private|protected|async)\s+)*([A-Za-z_]\w*)\s*\(", tail_clean)
            handler = hm.group(1) if hm and hm.group(1) not in {"constructor", "if", "for", "while"} else ""
            ep_path = join_url_path(ctrl_prefix, sub_path)
            found.append(
                {
                    "kind": "api",
                    "method": method,
                    "path": ep_path,
                    "full_path": ep_path,
                    "handler": handler,
                    "summary": "",
                    "tags": [],
                    "line": line_no(text, start + mm.start()),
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


def extract_repo_metadata(
    repo: Path,
    files: list[str],
    roots: list[str],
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

    # Scan MyBatis Mapper XML files across repo (outside CODE_SUFFIX)
    xml_tables_by_ns: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    xml_tables_by_method: dict[tuple[str, str], dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for xml_path in repo.rglob("*.xml"):
        rel = str(xml_path.relative_to(repo)).replace("\\", "/")
        if any(seg in rel.split("/") for seg in ("target", "build", "node_modules", ".git", ".idea", ".codemap")):
            continue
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
            for tbl in tbls:
                op = "R" if stmt_kind == "select" else "W"
                xml_tables_by_ns[ns][tbl].add(op)
                xml_tables_by_ns[simple_ns][tbl].add(op)
                xml_tables_by_method[(simple_ns, stmt_id)][tbl].add(op)

    # Detect FastAPI/Django and JS/TS Express/Fastify router mount prefixes
    py_router_mounts = _collect_py_router_mounts(repo, files)
    js_router_mounts = _collect_js_router_mounts(repo, files)

    def _resolve_py_mount(rel_path: str) -> str:
        no_ext = rel_path[:-3] if rel_path.endswith(".py") else rel_path
        for key, pfx in sorted(py_router_mounts.items(), key=lambda kv: -len(kv[0])):
            if no_ext == key or no_ext.endswith("/" + key):
                return pfx
        stem = Path(rel_path).stem
        if stem not in ("urls", "routes", "router", "views", "__init__"):
            return py_router_mounts.get(stem, "")
        return ""

    def _resolve_js_mount(rel_path: str) -> str:
        no_ext = re.sub(r"\.(?:js|ts|mjs|cjs)$", "", rel_path)
        for key, pfx in sorted(js_router_mounts.items(), key=lambda kv: -len(kv[0])):
            if no_ext == key or no_ext.endswith("/" + key):
                return pfx
        stem = Path(no_ext).stem
        if stem not in ("index", "routes", "router", "app", "server"):
            return js_router_mounts.get(stem, "")
        return ""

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
        if suffix in (".py", ".java", ".kt", ".go", ".ts", ".js", ".mjs", ".cjs", ".sql"):
            tbls = extract_sql_tables(text, strict_sql_context=(suffix != ".sql"), file_path=f)
            for tbl, ops in tbls.items():
                file_tables[f][tbl].update(ops)

        # Python extraction (real Python AST for 100% accuracy on nested decorators)
        if suffix == ".py":
            mount_pfx = _resolve_py_mount(f)
            py_eps, py_deps, py_sts = _extract_python_ast_routes(text, f, api_global_prefix, mount_prefix=mount_pfx)
            entries[f].extend(py_eps)
            depends_edges.extend(py_deps)
            file_statuses[f].update(py_sts)

        # Java / Kotlin extraction (supports multi-class files, Spring Boot, and JAX-RS)
        elif suffix in (".java", ".kt"):
            pkg_m = JAVA_PACKAGE.search(text)
            pkg = pkg_m.group(1) if pkg_m else ""
            file_statuses[f].update(_extract_java_statuses(text))

            prev_end = 0
            for cls_decl in JAVA_CLASS_DECL.finditer(text):
                if cls_decl.start() < prev_end:
                    # Nested inner class inside an already-scanned outer class
                    continue
                brace_open = cls_decl.end() - 1
                brace_close = _find_matching(text, brace_open, "{", "}")
                body_end = brace_close + 1 if brace_close != -1 else len(text)
                header = text[prev_end : cls_decl.start()]
                prev_end = body_end

                tag_m = JAVA_TAG_ANNOT.search(header)
                tags = [tag_m.group(1)] if tag_m else []

                cls_prefix = ""
                cm = JAVA_CLASS_MAPPING.search(header)
                if cm:
                    cls_prefix = cm.group(1)
                else:
                    jax_cm = re.search(r"@Path\s*\(\s*\"([^\"]+)\"\s*\)", header)
                    if jax_cm:
                        cls_prefix = jax_cm.group(1)

                kind = cls_decl.group(1)
                cls_name = cls_decl.group(2)
                fqn = f"{pkg}.{cls_name}" if pkg else cls_name
                java_classes_by_file[f].append({"kind": kind, "name": cls_name, "fqn": fqn})

                if fqn in xml_tables_by_ns or cls_name in xml_tables_by_ns:
                    src_tbls = xml_tables_by_ns.get(fqn) or xml_tables_by_ns.get(cls_name) or {}
                    for tbl, ops in src_tbls.items():
                        file_tables[f][tbl].update(ops)

                impls = cls_decl.group(4) or cls_decl.group(5) or ""
                if kind in ("class", "record") and impls:
                    for raw_iface in impls.split(","):
                        iface = re.sub(r"<[^>]+>|\([^)]*\)", "", raw_iface).strip()
                        if iface:
                            java_impl_map[iface].append({"file": f, "class_name": cls_name, "fqn": fqn})
                if kind == "class" and cls_name.endswith("Impl"):
                    guessed_iface = cls_name[:-4]
                    for cand in (guessed_iface, "I" + guessed_iface):
                        if not any(x["file"] == f for x in java_impl_map[cand]):
                            java_impl_map[cand].append({"file": f, "class_name": cls_name, "fqn": fqn})

                entries[f].extend(
                    _extract_java_routes(
                        text,
                        brace_open,
                        cls_prefix,
                        tags,
                        body_end=body_end,
                        is_kotlin=(suffix == ".kt"),
                    )
                )

        # Go extraction (Gin / Echo / Fiber / Chi / net/http + Group prefixes)
        elif suffix == ".go":
            entries[f].extend(_extract_go_routes(text))

        # JS / TS backend & frontend extraction
        if suffix in (".js", ".ts", ".mjs", ".cjs", ".jsx", ".tsx"):
            file_statuses[f].update(_extract_ts_statuses(text))

        if suffix in (".js", ".ts", ".mjs", ".cjs"):
            js_mount = _resolve_js_mount(f)
            for m in JS_ENDPOINT.finditer(text):
                raw_p = m.group(2)
                full_p = join_url_path(js_mount, raw_p) if js_mount else raw_p
                meth = "ANY" if m.group(1).lower() == "all" else m.group(1).upper()
                entries[f].append(
                    {
                        "kind": "api",
                        "method": meth,
                        "path": raw_p,
                        "full_path": full_p,
                        "handler": m.group(3) or "",
                        "summary": "",
                        "tags": [],
                        "line": line_no(text, m.start()),
                    }
                )
            for cm in JS_ROUTE_CHAIN.finditer(text):
                raw_p = cm.group(1)
                full_p = join_url_path(js_mount, raw_p) if js_mount else raw_p
                chain_body = cm.group(2)
                for hm in re.finditer(r"\.(get|post|put|delete|patch|all)\s*\(\s*([A-Za-z0-9_$.]+)?", chain_body):
                    meth = "ANY" if hm.group(1).lower() == "all" else hm.group(1).upper()
                    entries[f].append(
                        {
                            "kind": "api",
                            "method": meth,
                            "path": raw_p,
                            "full_path": full_p,
                            "handler": hm.group(2) or "",
                            "summary": "",
                            "tags": [],
                            "line": line_no(text, cm.start()),
                        }
                    )
            if "@Controller" in text:
                entries[f].extend(_extract_nestjs_routes(text))
            entries[f].extend(_extract_nextjs_routes(f, text))

        if suffix in (".js", ".ts", ".jsx", ".tsx", ".vue", ".svelte"):
            consts = dict(CONST_STR.findall(text))
            base_m = FRONT_BASE_URL.search(text)
            local_base_url = base_m.group(1) if base_m and base_m.group(1).startswith("/") else ""

            def resolve_tpl(url: str, table: dict[str, str] = consts, base_pfx: str = local_base_url) -> str:
                resolved = TEMPLATE_VAR.sub(lambda v: table.get(v.group(1), v.group(0)), url)
                if base_pfx and resolved.startswith("/") and not resolved.startswith((base_pfx.rstrip("/") + "/", "http://", "https://")):
                    return join_url_path(base_pfx, resolved)
                return resolved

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
                brace_start = m.start(1)
                brace_end = _find_matching(text, brace_start, "{", "}")
                if brace_end == -1 or brace_end - brace_start > 2000:
                    continue
                obj_body = text[brace_start + 1 : brace_end]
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

            for m in FRONT_FETCH_CALL.finditer(text):
                if m.start() in seen_call_pos:
                    continue
                url = resolve_tpl(m.group(1))
                if not url.startswith(("http://", "https://", "/", "${")):
                    continue
                opts = ""
                if m.group(2):
                    brace_start = m.start(2)
                    brace_end = _find_matching(text, brace_start, "{", "}")
                    if brace_end != -1:
                        opts = text[brace_start + 1 : min(brace_end, brace_start + 1200)]
                mm = FRONT_METHOD_FIELD.search(opts)
                entries[f].append(
                    {
                        "kind": "call",
                        "method": mm.group(1).upper() if mm else "GET",
                        "path": url,
                        "handler": _enclosing_js_function(text, m.start()),
                        "line": line_no(text, m.start()),
                    }
                )

        is_route_file = suffix in (".js", ".ts", ".jsx", ".tsx") and (
            "router" in f.lower()
            or "routes" in f.lower()
            or (suffix in (".jsx", ".tsx") and ("<Route" in text or "createBrowserRouter" in text or "useRoutes" in text))
        )
        if is_route_file:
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
