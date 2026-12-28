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
    r"\.(py|pyi|js|jsx|ts|tsx|vue|svelte|go|java|kt|cs|rb|php|rs|swift|scala|c|cc|cpp|h|hpp|sql|graphql|gql|prisma)$",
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
# Additional multi-language ORM & DDL patterns (Rust/Ruby/PHP/C#/Alembic/SQL DDL)
RUST_DIESEL_TABLE = re.compile(r"\bdiesel::table!\s*\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\(|\btable!\s*\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\(")
RUST_SEAORM_TABLE = re.compile(r"#\[sea_orm\s*\([^)]*table_name\s*=\s*\"([a-zA-Z_][a-zA-Z0-9_]*)\"")
RUBY_TABLE_NAME = re.compile(r"\bself\.table_name\s*=\s*[\"']([a-zA-Z_][a-zA-Z0-9_]*)[\"']")
PHP_TABLE_NAME = re.compile(r"\bprotected\s+\$table\s*=\s*[\"']([a-zA-Z_][a-zA-Z0-9_]*)[\"']")
CSHARP_TABLE_ATTR = re.compile(r"(?:\[Table\s*\(\s*\"([a-zA-Z_][a-zA-Z0-9_]*)\"|\.ToTable\s*\(\s*\"([a-zA-Z_][a-zA-Z0-9_]*)\")")
ALEMBIC_TABLE_OP = re.compile(r"\bop\.(?:create_table|alter_column|add_column|drop_table)\s*\(\s*[\"']([a-zA-Z_][a-zA-Z0-9_]*)[\"']")
SQL_DDL_RE = re.compile(
    r"\b(?:CREATE|ALTER)\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`\"'\[]?([a-zA-Z_][a-zA-Z0-9_]*(?:\.[a-zA-Z_][a-zA-Z0-9_]*)?)[`\"'\]]?",
    re.I,
)
PRISMA_SCHEMA_MODEL = re.compile(r"\bmodel\s+([A-Za-z_]\w*)\s*\{([^}]*)\}", re.S)
PRISMA_SCHEMA_MAP = re.compile(r"@@map\s*\(\s*\"([a-zA-Z_][a-zA-Z0-9_]*)\"\s*\)")
PY_TORTOISE_TABLE = re.compile(r"class\s+Meta\s*:\s*(?:[^\n]*\n\s+)*?(?:table|table_name)\s*=\s*[\"']([a-zA-Z_][a-zA-Z0-9_]*)[\"']")
TRPC_CALL = re.compile(
    r"\btrpc\.([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+)\.(useQuery|useMutation|query|mutate)\s*\(",
)

# External service / LLM / HTTP hints
EXTERNAL_HINT_PATTERNS = [
    ("LLM/大模型", re.compile(r"\b(openai|anthropic|gemini|chat\.completions|llm_client|vlm|dashscope|ollama|deepseek)\b", re.I)),
    ("外部HTTP接口", re.compile(r"\b(httpx\.|aiohttp\.|requests\.(?:get|post|put)|RestTemplate|WebClient|FeignClient|OkHttpClient|reqwest::|HttpClient)\b")),
    ("对象存储/文件", re.compile(r"\b(minio|oss2|boto3|s3_client|storage_provider|upload_file)\b", re.I)),
    ("Redis缓存/锁", re.compile(r"\b(redis|get_auth_user|StringRedisTemplate)\b", re.I)),
    ("消息队列/异步任务", re.compile(r"\b(celery|kafka|rabbitmq|rocketmq|BackgroundTasks|asyncio\.create_task|@Async|bullmq|sidekiq|@Scheduled|@Cron)\b", re.I)),
    ("OCR/ASR语音识别", re.compile(r"\b(ocr_client|asr_provider|whisper|paddleocr)\b", re.I)),
    ("PPT/Excel文档生成", re.compile(r"\b(python-pptx|pptx\.Presentation|openpyxl|pandas\.ExcelWriter|EasyExcel|poi)\b", re.I)),
    ("gRPC远程调用", re.compile(r"\b(grpc\.|@GrpcService|@GrpcClient|grpcio|ManagedChannel|tonic::)\b")),
    ("GraphQL接口", re.compile(r"\b(ApolloClient|GraphQLModule|@Resolver|strawberry\.type|graphene\.|async_graphql|HotChocolate)\b")),
    ("WebSocket/实时推送", re.compile(r"\b(EventSource|SocketIO|socket\.io|WebSocketServer|@WebSocketGateway|SignalR)\b")),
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


def _chain_prefix(*parts: str) -> str:
    """Join URL prefixes, skipping empty pieces so '' + '' does not become '/'."""
    out = ""
    for part in parts:
        if not part:
            continue
        out = join_url_path(out, part) if out else (part if str(part).startswith("/") else "/" + str(part))
    return out


# Directories MyBatis XML discovery never needs to enter. User --exclude
# patterns are applied on top of this list; directory symlinks are not followed.
_TREE_SKIP_DIRS = {"target", "build", "node_modules", ".git", ".idea", ".codemap"}


def _glob_match_parts(path_parts: list[str], pat_parts: list[str]) -> bool:
    """Match posix path segments against a glob that understands ``**``."""
    if not pat_parts:
        return not path_parts
    head, rest = pat_parts[0], pat_parts[1:]
    if head == "**":
        if _glob_match_parts(path_parts, rest):
            return True
        if path_parts and _glob_match_parts(path_parts[1:], pat_parts):
            return True
        return False
    if not path_parts:
        return False
    if fnmatch.fnmatchcase(path_parts[0], head):
        return _glob_match_parts(path_parts[1:], rest)
    return False


def _path_under_base(rel_dir: str, base: str) -> bool:
    if rel_dir == base or fnmatch.fnmatchcase(rel_dir, base):
        return True
    base_parts = [p for p in base.split("/") if p]
    rel_parts = [p for p in rel_dir.split("/") if p]
    if len(rel_parts) < len(base_parts):
        return False
    return all(fnmatch.fnmatchcase(r, b) for r, b in zip(rel_parts, base_parts, strict=False))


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
        if _glob_match_parts(parts, [seg for seg in p.split("/") if seg]):
            return True
    return False


def _iter_xml_files(repo: Path, excludes: list[str]):
    """Yield ``(rel_posix, path)`` for XML files without following directory symlinks."""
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
            if not name.lower().endswith(".xml"):
                continue
            full = base / name
            if full.is_symlink():
                continue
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

    # 0. Prisma schema.prisma models (`model Foo { @@map("foos") }`)
    if low_fp.endswith(".prisma"):
        for pm in PRISMA_SCHEMA_MODEL.finditer(text):
            model_name, body = pm.group(1), pm.group(2)
            mm = PRISMA_SCHEMA_MAP.search(body)
            raw_tbl = mm.group(1) if mm else re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", model_name).lower()
            if _is_valid_table(raw_tbl):
                tables[raw_tbl].add("R")
                tables[raw_tbl].add("W")
        return tables

    # 1. Explicit ORM / repository table defaults (high precision)
    is_repo_or_model = any(
        k in low_fp for k in ("repo", "dao", "mapper", "model", "entity", "db/", "database", "sql", "store", "orm", "migration", "alembic")
    )
    if is_repo_or_model or not file_path:
        for m in PY_TABLE_DEFAULT.finditer(text):
            tbl = m.group(1)
            if _is_valid_table(tbl):
                tables[tbl].add("R")
                tables[tbl].add("W")

    for pat in (
        PY_ORM_TABLE_ATTR,
        PY_SA_TABLE,
        PY_TORTOISE_TABLE,
        JAVA_TABLE_ANNOT,
        TYPEORM_ENTITY,
        GO_GORM_TABLE,
        DRIZZLE_TABLE,
        RUST_SEAORM_TABLE,
        RUBY_TABLE_NAME,
        PHP_TABLE_NAME,
        ALEMBIC_TABLE_OP,
    ):
        for m in pat.finditer(text):
            tbl = m.group(1)
            if _is_valid_table(tbl):
                tables[tbl].add("R")
                tables[tbl].add("W")

    for pat in (RUST_DIESEL_TABLE, CSHARP_TABLE_ATTR):
        for m in pat.finditer(text):
            tbl = m.group(1) or m.group(2) or ""
            if _is_valid_table(tbl):
                tables[tbl].add("R")
                tables[tbl].add("W")

    # Python SQLModel(table=True) class without explicit __tablename__
    for sm in re.finditer(r"class\s+([A-Za-z_]\w*)\s*\([^)]*\bSQLModel\b[^)]*\btable\s*=\s*True[^)]*\)\s*:", text):
        tbl = re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", sm.group(1)).lower()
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

    # 2. SQL DML & DDL extraction: require authentic SQL clause structure (prevents matching English docstrings or `from x import y`)
    if strict_sql_context:
        # Match actual string literals (Python/JS/TS/Java/Rust/Go/C#/PHP/Ruby) rather than raw code or imports
        str_lits = re.findall(r"(?:\"\"\"|''')([\s\S]{10,3000}?)(?:\"\"\"|''')", text)
        str_lits += re.findall(r"`([^`]{12,3000})`", text)
        str_lits += re.findall(r'r#+"([\s\S]{12,3000}?)"#+', text)
        str_lits += re.findall(r"(?<!\")\"([^\n\"]{12,500})\"(?!\")", text)
        str_lits += re.findall(r"(?<!')'([^\n']{12,500})'(?!')", text)
        chunks = [
            c for c in str_lits
            if (
                re.search(r"\bSELECT\b[\s\S]{1,400}\bFROM\b", c, re.I)
                or re.search(r"\bINSERT\s+(?:IGNORE\s+)?INTO\b", c, re.I)
                or re.search(r"\bUPDATE\s+[`\"'\[]?[a-zA-Z_][a-zA-Z0-9_]*[`\"'\]]?\s+SET\b", c, re.I)
                or re.search(r"\bDELETE\s+FROM\b", c, re.I)
                or re.search(r"\bCREATE\s+TABLE\b", c, re.I)
            )
            # Exclude Python docstrings / prompt prose that happen to say "select ... from ..."
            and not re.search(r"\bfrom\s+[a-zA-Z0-9_.]+\s+import\b", c)
            and (
                is_repo_or_model
                or re.search(r"\b(WHERE|VALUES|SET|LEFT\s+JOIN|INNER\s+JOIN|GROUP\s+BY|ORDER\s+BY|LIMIT|RETURNING|CREATE\s+TABLE)\b", c, re.I)
            )
        ]
    else:
        chunks = [text]

    for chunk in chunks:
        cleaned = re.sub(r"--[^\n]*", " ", chunk)
        cleaned = re.sub(r"/\*[\s\S]*?\*/", " ", cleaned)
        cleaned = re.sub(r"\bfrom\s+[a-zA-Z0-9_.]+\s+import\b", " ", cleaned)
        for m in SQL_DDL_RE.finditer(cleaned):
            tbl = m.group(1).split(".")[-1]
            if _is_valid_table(tbl):
                tables[tbl].add("R")
                tables[tbl].add("W")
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
    # Supports both ``router = APIRouter(...)`` and annotated ``router: APIRouter = APIRouter(...)``.
    routers: dict[str, tuple[str, list[str]]] = {}
    default_prefix = ""
    default_tags: list[str] = []
    for node in ast.walk(tree):
        assign_targets: list[ast.Name] = []
        assign_value: ast.Call | None = None
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            assign_targets = [t for t in node.targets if isinstance(t, ast.Name)]
            assign_value = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and isinstance(node.value, ast.Call):
            assign_targets = [node.target]
            assign_value = node.value
        if assign_value is not None and assign_targets:
            fn = assign_value.func
            fn_name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
            if fn_name in ("APIRouter", "Blueprint", "FastAPI"):
                pfx = ""
                tags: list[str] = []
                if fn_name == "APIRouter" and assign_value.args:
                    cand = _const_str(assign_value.args[0])
                    if cand.startswith("/"):
                        pfx = cand
                for kw in assign_value.keywords:
                    if kw.arg in ("prefix", "url_prefix", "root_path"):
                        pfx = _const_str(kw.value) or pfx
                    elif kw.arg == "tags":
                        tags = _const_str_list(kw.value)
                if not default_prefix and pfx:
                    default_prefix = pfx
                if not default_tags and tags:
                    default_tags = tags
                for assigned in assign_targets:
                    routers[assigned.id] = (pfx, tags)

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
        if obj_name in routers:
            pfx, r_tags = routers[obj_name]
        elif obj_name == "app":
            # Keep ``@app.get("/health")`` isolated from another router's prefix.
            pfx, r_tags = "", []
        else:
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

    # 2. Extract decorated route handlers, async jobs, and GraphQL resolvers
    HTTP_METHODS = {"get", "post", "put", "delete", "patch", "websocket", "route", "api_route"}
    VALID_HTTP = {"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                # 2a. Bare decorators: @shared_task, @celery.task, @strawberry.field, @strawberry.mutation
                if isinstance(dec, ast.Name):
                    dname = dec.id.lower()
                    if dname in ("shared_task", "task"):
                        found_entries.append(
                            {
                                "kind": "job",
                                "method": "JOB",
                                "path": f"job:{node.name}",
                                "full_path": f"job:{node.name}",
                                "handler": node.name,
                                "summary": "Celery async task",
                                "tags": [],
                                "line": dec.lineno,
                            }
                        )
                    continue
                if isinstance(dec, ast.Attribute):
                    dattr = dec.attr.lower()
                    if dattr in ("task", "shared_task"):
                        found_entries.append(
                            {
                                "kind": "job",
                                "method": "JOB",
                                "path": f"job:{node.name}",
                                "full_path": f"job:{node.name}",
                                "handler": node.name,
                                "summary": "Async task",
                                "tags": [],
                                "line": dec.lineno,
                            }
                        )
                    elif dattr in ("field", "mutation", "subscription") and isinstance(dec.value, ast.Name) and dec.value.id.lower() in ("strawberry", "query", "mutation", "subscription"):
                        op_type = "MUTATION" if dattr == "mutation" or dec.value.id.lower() == "mutation" else ("SUBSCRIPTION" if dattr == "subscription" else "QUERY")
                        found_entries.append(
                            {
                                "kind": "graphql",
                                "method": op_type,
                                "path": f"graphql:{node.name}",
                                "full_path": f"graphql:{node.name}",
                                "handler": node.name,
                                "summary": "GraphQL resolver",
                                "tags": [],
                                "line": dec.lineno,
                            }
                        )
                    continue
                if not isinstance(dec, ast.Call):
                    continue

                # 2b. Bare call decorators: Litestar @get("/x"), DRF @action(...), Celery @shared_task(...)
                if isinstance(dec.func, ast.Name):
                    fn_low = dec.func.id.lower()
                    if fn_low in HTTP_METHODS:
                        sub_path = _const_str(dec.args[0]) if dec.args else ""
                        if sub_path.startswith("/"):
                            _emit_py_endpoint("", [fn_low.upper()] if fn_low not in ("route", "api_route") else ["ANY"], sub_path, node.name, "", [], dec.lineno)
                    elif fn_low == "action":
                        url_path = node.name
                        explicit_methods = ["GET"]
                        detail = False
                        for kw in dec.keywords:
                            if kw.arg == "url_path":
                                url_path = _const_str(kw.value) or url_path
                            elif kw.arg == "methods":
                                ms = [m.upper() for m in _const_str_list(kw.value) if m.upper() in VALID_HTTP]
                                if ms:
                                    explicit_methods = ms
                            elif kw.arg == "detail" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, bool):
                                detail = kw.value.value
                        sub_p = f"/{{id}}/{url_path.lstrip('/')}" if detail else f"/{url_path.lstrip('/')}"
                        _emit_py_endpoint("", explicit_methods, sub_p, node.name, "DRF action", [], dec.lineno)
                    elif fn_low in ("shared_task", "task", "scheduled_job"):
                        job_name = _const_str(dec.args[0]) if dec.args else ""
                        for kw in dec.keywords:
                            if kw.arg in ("name", "id") and not job_name:
                                job_name = _const_str(kw.value)
                        found_entries.append(
                            {
                                "kind": "job",
                                "method": "JOB",
                                "path": f"job:{job_name or node.name}",
                                "full_path": f"job:{job_name or node.name}",
                                "handler": node.name,
                                "summary": "Async/scheduled task",
                                "tags": [],
                                "line": dec.lineno,
                            }
                        )
                    continue

                if not isinstance(dec.func, ast.Attribute):
                    continue
                meth = dec.func.attr.lower()
                obj_name = dec.func.value.id if isinstance(dec.func.value, ast.Name) else ""
                if meth in ("task", "shared_task", "scheduled_job", "cron", "periodic_task"):
                    job_name = ""
                    for kw in dec.keywords:
                        if kw.arg in ("name", "id", "trigger"):
                            job_name = _const_str(kw.value) or job_name
                    found_entries.append(
                        {
                            "kind": "job",
                            "method": "JOB",
                            "path": f"job:{job_name or node.name}",
                            "full_path": f"job:{job_name or node.name}",
                            "handler": node.name,
                            "summary": "Async/scheduled task",
                            "tags": [],
                            "line": dec.lineno,
                        }
                    )
                    continue
                if meth in ("field", "mutation", "subscription") and obj_name.lower() in ("strawberry", "query", "mutation", "subscription"):
                    gql_name = _const_str(dec.args[0]) if dec.args else node.name
                    op_type = "MUTATION" if meth == "mutation" or obj_name.lower() == "mutation" else ("SUBSCRIPTION" if meth == "subscription" else "QUERY")
                    found_entries.append(
                        {
                            "kind": "graphql",
                            "method": op_type,
                            "path": f"graphql:{gql_name}",
                            "full_path": f"graphql:{gql_name}",
                            "handler": node.name,
                            "summary": "GraphQL resolver",
                            "tags": [],
                            "line": dec.lineno,
                        }
                    )
                    continue
                if meth not in HTTP_METHODS:
                    continue
                sub_path = _const_str(dec.args[0]) if dec.args else ""
                summary = ""
                ep_tags: list[str] = []
                explicit_methods = []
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

        # 3. Imperative router.add_api_route / add_url_rule / DRF router.register / Tornado Application([...])
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute):
                attr = node.func.attr
                obj_name = node.func.value.id if isinstance(node.func.value, ast.Name) else ""
                if attr in ("add_api_route", "add_url_rule"):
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
                elif attr == "register" and len(node.args) >= 2 and ("router" in obj_name.lower() or "route" in obj_name.lower()):
                    raw_pfx = _const_str(node.args[0]).strip("^$/")
                    handler = _expr_handler_name(node.args[1])
                    if raw_pfx and handler:
                        _emit_py_endpoint(obj_name, ["ANY"], "/" + raw_pfx, handler, "DRF ViewSet", [], node.lineno)
            # Tornado Application([(r"/items/([0-9]+)", ItemHandler), ...]) and URLSpec(r"/...", Handler)
            fn_name = _expr_handler_name(node.func)
            if fn_name == "Application" and node.args and isinstance(node.args[0], (ast.List, ast.Tuple)):
                for elt in node.args[0].elts:
                    if isinstance(elt, ast.Tuple) and len(elt.elts) >= 2:
                        raw_p = _const_str(elt.elts[0]).lstrip("^").rstrip("$")
                        handler = _expr_handler_name(elt.elts[1])
                        if raw_p.startswith("/") and handler:
                            _emit_py_endpoint("", ["ANY"], raw_p, handler, "Tornado handler", [], elt.lineno)
            elif fn_name == "URLSpec" and len(node.args) >= 2:
                raw_p = _const_str(node.args[0]).lstrip("^").rstrip("$")
                handler = _expr_handler_name(node.args[1])
                if raw_p.startswith("/") and handler:
                    _emit_py_endpoint("", ["ANY"], raw_p, handler, "Tornado URLSpec", [], node.lineno)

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


def _assigned_names(node: ast.AST) -> list[tuple[str, ast.AST | None]]:
    """Names bound by ``Assign`` or annotated ``AnnAssign`` (``router: APIRouter = ...``)."""
    if isinstance(node, ast.Assign):
        return [(t.id, node.value) for t in node.targets if isinstance(t, ast.Name)]
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return [(node.target.id, node.value)]
    return []


def _call_name(node: ast.AST | None) -> str:
    if not isinstance(node, ast.Call):
        return ""
    fn = node.func
    if isinstance(fn, ast.Name):
        return fn.id
    if isinstance(fn, ast.Attribute):
        return fn.attr
    return ""


def _router_own_prefix(call: ast.Call) -> str:
    fn_name = _call_name(call)
    pfx = ""
    if fn_name == "APIRouter" and call.args:
        cand = _const_str(call.args[0])
        if cand.startswith("/"):
            pfx = cand
    for kw in call.keywords:
        if kw.arg in ("prefix", "url_prefix"):
            pfx = _const_str(kw.value) or pfx
    return pfx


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


def _record_mount(mounts: dict[str, str], key: str, prefix: str) -> None:
    if not key or not prefix:
        return
    prev = mounts.get(key, "")
    if not prev or len(prefix) >= len(prev):
        mounts[key] = prefix


def _collect_py_router_mounts(repo: Path, files: list[str]) -> dict[str, str]:
    """Scan Python files for include_router mounts, composing nested parent prefixes.

    ``api.include_router(users.router, prefix="/v3")`` plus ``app.include_router(api)``
    contributes the parent ``APIRouter(prefix="/api")`` so child routes resolve to
    ``/api/v3/...`` rather than ``/v3/...``. Mounts without an include prefix are
    kept so parent composition still runs.
    """
    mounts: dict[str, str] = {}
    known = {f.replace("\\", "/") for f in files}
    trees: dict[str, ast.AST] = {}
    texts: dict[str, str] = {}
    for f in files:
        rel = f.replace("\\", "/")
        if not rel.endswith(".py"):
            continue
        try:
            txt = (repo / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        texts[rel] = txt
        if "include_router" not in txt and "include(" not in txt and "APIRouter" not in txt and "Blueprint" not in txt:
            continue
        try:
            trees[rel] = ast.parse(txt, filename=rel)
        except SyntaxError:
            continue

    own_prefix: dict[tuple[str, str], str] = {}
    for rel, tree in trees.items():
        for node in ast.walk(tree):
            for name, value in _assigned_names(node):
                if isinstance(value, ast.Call) and _call_name(value) in ("APIRouter", "Blueprint"):
                    own_prefix[(rel, name)] = _router_own_prefix(value)

    app_mounts: list[tuple[tuple[str, str], str]] = []
    children: dict[tuple[str, str], list[tuple[tuple[str, str], str]]] = defaultdict(list)
    unresolved_includes: list[tuple[str, str, str]] = []

    for rel, tree in trees.items():
        name_bindings: dict[str, tuple[str, str]] = {}
        module_bindings: dict[str, str] = {}
        alias_to_mod: dict[str, str] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                parts = _module_parts(rel, node.module, node.level)
                mod_file = _dotted_to_file(repo, parts, known) if parts else None
                mod = (node.module or "").strip(".")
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
                    parts = [p for p in alias.name.split(".") if p]
                    mod_file = _dotted_to_file(repo, parts, known)
                    if mod_file and (alias.asname or "." not in alias.name):
                        module_bindings[alias.asname or alias.name] = mod_file

        def resolve(
            expr: ast.AST,
            *,
            _rel: str = rel,
            _names: dict[str, tuple[str, str]] = name_bindings,
            _mods: dict[str, str] = module_bindings,
        ) -> tuple[str, str] | None:
            if isinstance(expr, ast.Name):
                if expr.id in _names:
                    return _names[expr.id]
                if (_rel, expr.id) in own_prefix:
                    return (_rel, expr.id)
                return None
            if isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name):
                bound = _mods.get(expr.value.id)
                if bound:
                    return (bound, expr.attr)
            return None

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
                child = resolve(node.args[0])
                parent = resolve(fn.value) if isinstance(fn, ast.Attribute) else None
                if child:
                    if parent and parent in own_prefix:
                        children[parent].append((child, pfx))
                    else:
                        app_mounts.append((child, pfx))
                else:
                    arg0 = node.args[0]
                    resolved = ""
                    if isinstance(arg0, ast.Attribute) and isinstance(arg0.value, ast.Name):
                        resolved = alias_to_mod.get(arg0.value.id, arg0.value.id)
                    elif isinstance(arg0, ast.Name):
                        resolved = alias_to_mod.get(arg0.id, arg0.id)
                    if resolved:
                        unresolved_includes.append((resolved, pfx, rel))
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

    for (rel, _var), prefixes in mounted.items():
        chosen = ""
        for prefix in prefixes:
            if prefix and (not chosen or len(prefix) >= len(chosen)):
                chosen = prefix
        if not chosen:
            continue
        no_ext = rel[:-3] if rel.endswith(".py") else rel
        _record_mount(mounts, no_ext, chosen)
        stem = Path(rel).stem
        if stem not in ("urls", "routes", "router", "views", "__init__"):
            _record_mount(mounts, stem, chosen)

    # Fallback for include_router targets that import resolution could not bind.
    for resolved, pfx, _src in unresolved_includes:
        if not pfx:
            continue
        stem = resolved.rsplit(".", 1)[-1]
        _record_mount(mounts, stem, pfx)
        _record_mount(mounts, resolved.replace(".", "/"), pfx)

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


def _extract_rust_routes(text: str) -> tuple[list[dict[str, Any]], set[str]]:
    """Extract Rust Axum (.route/.nest), Actix-web & Rocket routes and status enums."""
    found: list[dict[str, Any]] = []
    statuses: set[str] = set()

    # Rust status/state enums: `enum OrderStatus { Pending, Paid }`
    for em in re.finditer(r"\benum\s+(\w*(?:Status|State|Stage|Step|Phase)\w*)\s*\{", text):
        end = _find_matching(text, em.end() - 1, "{", "}")
        if end == -1:
            continue
        for seg in text[em.end() : end].split(","):
            vm = re.match(r"^\s*(?:#\[[^\]]*\]\s*)*([A-Z][A-Za-z0-9_]{1,39})\b", seg)
            if vm:
                statuses.add(vm.group(1))

    # Track `.nest("/api", ...)` prefixes when routes appear inside the nested expression
    nest_spans: list[tuple[int, int, str]] = []
    for nm in re.finditer(r"\.nest\s*\(\s*\"([^\"]+)\"\s*,", text):
        open_paren = text.find("(", nm.start())
        close_paren = _find_matching(text, open_paren, "(", ")") if open_paren != -1 else -1
        if close_paren != -1:
            nest_spans.append((open_paren, close_paren, nm.group(1)))

    # 1. Axum: `.route("/orders/:id", get(get_order).post(create_order))`
    for rm in re.finditer(r"\.route\s*\(\s*\"([^\"]+)\"\s*,", text):
        open_paren = text.find("(", rm.start())
        close_paren = _find_matching(text, open_paren, "(", ")") if open_paren != -1 else -1
        if close_paren == -1:
            continue
        raw_path = rm.group(1)
        pfx = ""
        for ns, ne, npfx in nest_spans:
            if ns < rm.start() < ne:
                pfx = join_url_path(pfx, npfx) if pfx else npfx
        full_p = join_url_path(pfx, raw_path) if pfx else raw_path
        args_body = text[rm.end() : close_paren]
        for hm in re.finditer(r"\b(get|post|put|delete|patch|any)\s*\(\s*([A-Za-z0-9_:]+)\s*\)", args_body):
            meth = "ANY" if hm.group(1) == "any" else hm.group(1).upper()
            handler = hm.group(2).rsplit("::", 1)[-1]
            found.append(
                {
                    "kind": "api",
                    "method": meth,
                    "path": raw_path,
                    "full_path": full_p,
                    "handler": handler,
                    "summary": "",
                    "tags": [],
                    "line": line_no(text, rm.start()),
                }
            )

    # 2. Actix-web & Rocket attribute macros: `#[get("/orders/{id}")] async fn get_order(...)`
    for am in re.finditer(
        r"#\[\s*(?:actix_web::|rocket::)?(get|post|put|delete|patch)\s*\(\s*\"([^\"]+)\"[^)]*\)\s*\]"
        r"(?:\s*#\[[^\]]*\])*\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+([a-zA-Z_]\w*)\s*\(",
        text,
        re.S,
    ):
        meth = am.group(1).upper()
        raw_path = am.group(2)
        handler = am.group(3)
        found.append(
            {
                "kind": "api",
                "method": meth,
                "path": raw_path,
                "full_path": raw_path,
                "handler": handler,
                "summary": "",
                "tags": [],
                "line": line_no(text, am.start()),
            }
        )
    return found, statuses


def _extract_ruby_routes(text: str) -> list[dict[str, Any]]:
    """Extract Ruby on Rails config/routes.rb endpoints (namespace, scope, resources, verb routes)."""
    found: list[dict[str, Any]] = []
    prefix_stack: list[tuple[int, str]] = []
    for idx, raw_ln in enumerate(text.splitlines(), 1):
        stripped = raw_ln.split("#", 1)[0].strip()
        if not stripped:
            continue
        indent = len(raw_ln) - len(raw_ln.lstrip(" "))
        while prefix_stack and stripped == "end" and indent <= prefix_stack[-1][0]:
            prefix_stack.pop()
            break
        if stripped == "end":
            continue

        ns_m = re.match(r"^(?:namespace|scope)\s+[:\"']([^\"'\s,]+)", stripped)
        if ns_m and stripped.endswith("do"):
            seg = "/" + ns_m.group(1).strip("/:")
            prefix_stack.append((indent, seg))
            continue

        cur_pfx = ""
        for _, seg in prefix_stack:
            cur_pfx = join_url_path(cur_pfx, seg)

        res_m = re.match(r"^resources?\s+:([a-zA-Z_]\w*)", stripped)
        if res_m:
            res_name = res_m.group(1)
            ep_path = "/" + res_name
            full_p = join_url_path(cur_pfx, ep_path) if cur_pfx else ep_path
            found.append(
                {
                    "kind": "api",
                    "method": "ANY",
                    "path": ep_path,
                    "full_path": full_p,
                    "handler": f"{res_name}_controller",
                    "summary": "Rails resource",
                    "tags": [],
                    "line": idx,
                }
            )
            continue

        vm = re.match(
            r"^(get|post|put|patch|delete|match)\s+[\"']([^\"']+)[\"'](?:.*?(?:to:|=>)\s*[\"']([^\"']+)[\"'])?",
            stripped,
        )
        if vm:
            meth = "ANY" if vm.group(1) == "match" else vm.group(1).upper()
            raw_p = vm.group(2)
            ep_path = raw_p if raw_p.startswith("/") else "/" + raw_p
            full_p = join_url_path(cur_pfx, ep_path) if cur_pfx else ep_path
            handler = (vm.group(3) or "").replace("#", ".")
            found.append(
                {
                    "kind": "api",
                    "method": meth,
                    "path": ep_path,
                    "full_path": full_p,
                    "handler": handler,
                    "summary": "",
                    "tags": [],
                    "line": idx,
                }
            )
    return found


def _extract_php_routes(text: str) -> list[dict[str, Any]]:
    """Extract PHP Laravel (Route::get/prefix/apiResource) and Symfony (#[Route(...)]) endpoints."""
    found: list[dict[str, Any]] = []

    # Track Laravel `Route::prefix('api/v1')->group(function () { ... })` blocks
    group_spans: list[tuple[int, int, str]] = []
    for gm in re.finditer(r"Route::prefix\s*\(\s*[\"']([^\"']+)[\"']\s*\)\s*->\s*group\s*\(\s*function\s*\([^)]*\)\s*\{", text):
        b_open = gm.end() - 1
        b_close = _find_matching(text, b_open, "{", "}")
        if b_close != -1:
            group_spans.append((b_open, b_close, "/" + gm.group(1).strip("/")))

    def _pfx_at(pos: int) -> str:
        pfx = ""
        for bs, be, bp in group_spans:
            if bs < pos < be:
                pfx = join_url_path(pfx, bp) if pfx else bp
        return pfx

    # 1. Laravel verb routes: `Route::get('/orders/{id}', [OrderController::class, 'show'])`
    for m in re.finditer(
        r"Route::(get|post|put|patch|delete|any)\s*\(\s*[\"']([^\"']+)[\"']\s*,\s*(?:\[\s*([A-Za-z0-9_\\]+)::class\s*,\s*[\"']([A-Za-z_]\w*)[\"']\s*\]|[\"']([^\"']+)[\"'])?",
        text,
    ):
        meth = "ANY" if m.group(1).lower() == "any" else m.group(1).upper()
        raw_p = "/" + m.group(2).lstrip("/")
        pfx = _pfx_at(m.start())
        full_p = join_url_path(pfx, raw_p) if pfx else raw_p
        handler = m.group(4) or (m.group(5) or "").replace("@", ".") or (m.group(3) or "").rsplit("\\", 1)[-1]
        found.append(
            {
                "kind": "api",
                "method": meth,
                "path": raw_p,
                "full_path": full_p,
                "handler": handler,
                "summary": "",
                "tags": [],
                "line": line_no(text, m.start()),
            }
        )

    # 2. Laravel `Route::apiResource('orders', OrderController::class)` / `Route::resource(...)`
    for rm in re.finditer(
        r"Route::(?:apiResource|resource)\s*\(\s*[\"']([^\"']+)[\"']\s*,\s*([A-Za-z0-9_\\]+)(?:::class)?",
        text,
    ):
        raw_p = "/" + rm.group(1).lstrip("/")
        pfx = _pfx_at(rm.start())
        full_p = join_url_path(pfx, raw_p) if pfx else raw_p
        handler = rm.group(2).rsplit("\\", 1)[-1]
        found.append(
            {
                "kind": "api",
                "method": "ANY",
                "path": raw_p,
                "full_path": full_p,
                "handler": handler,
                "summary": "Laravel resource",
                "tags": [],
                "line": line_no(text, rm.start()),
            }
        )

    # 3. Symfony PHP 8 attributes: `#[Route('/orders', methods: ['GET', 'POST'])] public function list()`
    for sm in re.finditer(
        r"#\[Route\s*\(\s*[\"']([^\"']+)[\"']([^)]*)\)\s*\]\s*(?:#\[[^\]]*\]\s*)*(?:public\s+)?(?:static\s+)?function\s+([a-zA-Z_]\w*)\s*\(",
        text,
        re.S,
    ):
        raw_p = "/" + sm.group(1).lstrip("/")
        tail = sm.group(2) or ""
        handler = sm.group(3)
        mm = re.search(r"methods\s*:\s*\[([^\]]+)\]", tail)
        methods = [x.upper() for x in re.findall(r"[\"'](GET|POST|PUT|DELETE|PATCH)[\"']", mm.group(1), re.I)] if mm else ["ANY"]
        for meth in methods or ["ANY"]:
            found.append(
                {
                    "kind": "api",
                    "method": meth,
                    "path": raw_p,
                    "full_path": raw_p,
                    "handler": handler,
                    "summary": "",
                    "tags": [],
                    "line": line_no(text, sm.start()),
                }
            )
    return found


def _extract_csharp_routes(text: str) -> tuple[list[dict[str, Any]], set[str]]:
    """Extract C# / ASP.NET Core controller & Minimal API routes and status enums."""
    found: list[dict[str, Any]] = []
    statuses: set[str] = set()

    # C# status enums
    for em in re.finditer(r"\benum\s+(\w*(?:Status|State|Stage|Step|Phase)\w*)\s*\{", text):
        end = _find_matching(text, em.end() - 1, "{", "}")
        if end == -1:
            continue
        for seg in text[em.end() : end].split(","):
            km = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]{1,39})\b", seg)
            if km:
                statuses.add(km.group(1))

    # 1. Controller class-level `[Route("api/[controller]")]` + `[HttpGet("...")]`
    cls_re = re.compile(
        r"(?:\[(?:[^\[\]]|\[[^\[\]]*\])+\]\s*)*\b(?:public|internal)\s+(?:sealed\s+|abstract\s+|partial\s+)*class\s+([A-Za-z_]\w*)[^{]*\{",
        re.S,
    )
    for cm in cls_re.finditer(text):
        header = cm.group(0)
        cls_name = cm.group(1)
        b_open = cm.end() - 1
        b_close = _find_matching(text, b_open, "{", "}")
        body = text[b_open : b_close + 1] if b_close != -1 else text[b_open:]

        ctrl_token = re.sub(r"Controller$", "", cls_name).lower()
        rm = re.search(r"\[Route\s*\(\s*\"([^\"]+)\"\s*\)\]", header)
        cls_pfx = rm.group(1).replace("[controller]", ctrl_token) if rm else ""
        if cls_pfx and not cls_pfx.startswith("/"):
            cls_pfx = "/" + cls_pfx

        for am in re.finditer(
            r"\[Http(Get|Post|Put|Delete|Patch)(?:\s*\(\s*(?:Template\s*=\s*)?\"([^\"]*)\"[^)]*\))?\]"
            r"(?:\s*\[[^\]]+\])*\s*(?:public|private|protected|internal)\s+(?:async\s+)?[A-Za-z0-9_<>,\s\[\]?]+\s+([A-Za-z_]\w*)\s*\(",
            body,
            re.S,
        ):
            meth = am.group(1).upper()
            sub_p = am.group(2) or ""
            handler = am.group(3)
            full_p = join_url_path(cls_pfx, sub_p) if cls_pfx else ("/" + sub_p.lstrip("/") if sub_p else "/")
            found.append(
                {
                    "kind": "api",
                    "method": meth,
                    "path": sub_p or "/",
                    "full_path": full_p,
                    "handler": handler,
                    "summary": "",
                    "tags": [],
                    "line": line_no(text, b_open + am.start()),
                }
            )

    # 2. ASP.NET Minimal API: `app.MapGet("/orders/{id}", GetOrder)`
    for mm in re.finditer(
        r"\b[A-Za-z_]\w*\.Map(Get|Post|Put|Delete|Patch)\s*\(\s*\"([^\"]+)\"\s*,\s*([A-Za-z0-9_.]+)?",
        text,
    ):
        meth = mm.group(1).upper()
        raw_p = "/" + mm.group(2).lstrip("/")
        found.append(
            {
                "kind": "api",
                "method": meth,
                "path": raw_p,
                "full_path": raw_p,
                "handler": (mm.group(3) or "").rsplit(".", 1)[-1],
                "summary": "Minimal API",
                "tags": [],
                "line": line_no(text, mm.start()),
            }
        )
    return found, statuses


def _extract_graphql_entries(rel_file: str, text: str, suffix: str) -> list[dict[str, Any]]:
    """Extract GraphQL queries/mutations/subscriptions from SDL (.graphql/.gql), TS/NestJS, and Spring Java/Kotlin."""
    found: list[dict[str, Any]] = []
    if suffix in (".graphql", ".gql"):
        for tm in re.finditer(r"\b(?:extend\s+)?type\s+(Query|Mutation|Subscription)\s*\{", text):
            op_kind = tm.group(1).upper()
            b_open = tm.end() - 1
            b_close = _find_matching(text, b_open, "{", "}")
            if b_close == -1:
                continue
            body = text[b_open + 1 : b_close]
            for fm in re.finditer(r"^\s*([a-zA-Z_]\w*)\s*(?:\([^)]*\))?\s*:", body, re.M):
                fname = fm.group(1)
                found.append(
                    {
                        "kind": "graphql",
                        "method": op_kind,
                        "path": f"graphql:{fname}",
                        "full_path": f"graphql:{fname}",
                        "handler": fname,
                        "summary": f"GraphQL {tm.group(1)}",
                        "tags": [],
                        "line": line_no(text, b_open + 1 + fm.start()),
                    }
                )
        return found

    if suffix in (".ts", ".js", ".mjs", ".cjs"):
        for m in re.finditer(
            r"@(Query|Mutation|Subscription)\s*\((?:[^()]|\([^()]*\))*\)(?:\s*@[A-Za-z0-9_]+\((?:[^()]|\([^()]*\))*\))*\s*(?:public\s+)?(?:async\s+)?([a-zA-Z_]\w*)\s*\(",
            text,
            re.S,
        ):
            op_kind = m.group(1).upper()
            handler = m.group(2)
            found.append(
                {
                    "kind": "graphql",
                    "method": op_kind,
                    "path": f"graphql:{handler}",
                    "full_path": f"graphql:{handler}",
                    "handler": handler,
                    "summary": f"GraphQL {m.group(1)}",
                    "tags": [],
                    "line": line_no(text, m.start()),
                }
            )
    elif suffix in (".java", ".kt"):
        for m in re.finditer(
            r"@(Query|Mutation|Subscription)Mapping(?:\s*\([^)]*\))?(?:\s*@[A-Za-z0-9_]+(?:\([^)]*\))?)*\s*(?:(?:public|protected|private|suspend)\s+)*(?:fun\s+|[A-Za-z0-9_<>,\s\[\]?]+\s+)([a-zA-Z_]\w*)\s*\(",
            text,
            re.S,
        ):
            op_kind = m.group(1).upper()
            handler = m.group(2)
            found.append(
                {
                    "kind": "graphql",
                    "method": op_kind,
                    "path": f"graphql:{handler}",
                    "full_path": f"graphql:{handler}",
                    "handler": handler,
                    "summary": f"Spring GraphQL {m.group(1)}",
                    "tags": [],
                    "line": line_no(text, m.start()),
                }
            )
    return found


def _extract_async_jobs(text: str, suffix: str) -> list[dict[str, Any]]:
    """Extract scheduled cron tasks and message queue consumers across Java/Kotlin, TS/JS, and Go."""
    found: list[dict[str, Any]] = []
    if suffix in (".java", ".kt"):
        for m in re.finditer(
            r"@(Scheduled|KafkaListener|RabbitListener|SqsListener|JmsListener)\s*\(([^)]*)\)"
            r"(?:\s*@[A-Za-z0-9_]+(?:\([^)]*\))?)*\s*(?:(?:public|protected|private|suspend)\s+)*(?:fun\s+|[A-Za-z0-9_<>,\s\[\]?]+\s+)([a-zA-Z_]\w*)\s*\(",
            text,
            re.S,
        ):
            ann, args_s, handler = m.group(1), m.group(2), m.group(3)
            label_m = re.search(r"\"([^\"]{1,60})\"", args_s)
            tag = label_m.group(1) if label_m else handler
            kind_lbl = "CRON" if ann == "Scheduled" else "QUEUE"
            found.append(
                {
                    "kind": "job",
                    "method": kind_lbl,
                    "path": f"{kind_lbl.lower()}:{tag}",
                    "full_path": f"{kind_lbl.lower()}:{tag}",
                    "handler": handler,
                    "summary": f"@{ann}",
                    "tags": [],
                    "line": line_no(text, m.start()),
                }
            )
    elif suffix in (".ts", ".js", ".mjs", ".cjs"):
        for m in re.finditer(
            r"@(Cron|Process|MessagePattern|EventPattern)\s*\(([^)]*)\)(?:\s*@[A-Za-z0-9_]+\([^)]*\))*\s*(?:public\s+)?(?:async\s+)?([a-zA-Z_]\w*)\s*\(",
            text,
            re.S,
        ):
            ann, args_s, handler = m.group(1), m.group(2), m.group(3)
            label_m = re.search(r"[\"'`]([^\"'`]{1,60})[\"'`]", args_s)
            tag = label_m.group(1) if label_m else handler
            kind_lbl = "CRON" if ann == "Cron" else "QUEUE"
            found.append(
                {
                    "kind": "job",
                    "method": kind_lbl,
                    "path": f"{kind_lbl.lower()}:{tag}",
                    "full_path": f"{kind_lbl.lower()}:{tag}",
                    "handler": handler,
                    "summary": f"@{ann}",
                    "tags": [],
                    "line": line_no(text, m.start()),
                }
            )
        for wm in re.finditer(r"\bnew\s+Worker\s*\(\s*[\"'`]([^\"'`]+)[\"'`]", text):
            qname = wm.group(1)
            found.append(
                {
                    "kind": "job",
                    "method": "QUEUE",
                    "path": f"queue:{qname}",
                    "full_path": f"queue:{qname}",
                    "handler": _enclosing_js_function(text, wm.start()) or f"{qname}_worker",
                    "summary": "BullMQ Worker",
                    "tags": [],
                    "line": line_no(text, wm.start()),
                }
            )
    elif suffix == ".go":
        for cm in re.finditer(r"\.AddFunc\s*\(\s*\"([^\"]+)\"\s*,\s*([A-Za-z0-9_.]+)", text):
            found.append(
                {
                    "kind": "job",
                    "method": "CRON",
                    "path": f"cron:{cm.group(1)}",
                    "full_path": f"cron:{cm.group(1)}",
                    "handler": cm.group(2).rsplit(".", 1)[-1],
                    "summary": "Go cron job",
                    "tags": [],
                    "line": line_no(text, cm.start()),
                }
            )
    return found


def _extract_filebased_pages(rel_file: str, text: str) -> list[dict[str, Any]]:
    """Infer frontend page routes from Next.js App Router, Nuxt pages/, and SvelteKit +page.svelte."""
    norm = rel_file.replace("\\", "/")
    if "/api/" in f"/{norm}":
        return []

    def _norm_seg(seg: str) -> str:
        if seg.startswith("(") and seg.endswith(")"):
            return ""
        m_catch = re.match(r"^\[\.\.\.(.+)\]$", seg)
        if m_catch:
            return f":{m_catch.group(1)}"
        m_dyn = re.match(r"^\[(.+)\]$", seg)
        if m_dyn:
            return f":{m_dyn.group(1)}"
        return seg

    page_path = ""
    title = ""
    # 1. Next.js App Router: app/**/page.tsx|jsx
    m_next = re.search(r"(?:^|/)app/(.*)page\.(?:tsx|jsx|ts|js)$", norm)
    if m_next:
        parts = [_norm_seg(s) for s in m_next.group(1).strip("/").split("/") if s]
        parts = [p for p in parts if p]
        page_path = "/" + "/".join(parts)
        title = (parts[-1] if parts else "Home").lstrip(":")
    # 2. SvelteKit: routes/**/+page.svelte
    elif norm.endswith("+page.svelte") and ("/routes/" in f"/{norm}"):
        sub = re.sub(r"^.*?routes/", "", norm)
        sub = re.sub(r"/?\+page\.svelte$", "", sub)
        parts = [_norm_seg(s) for s in sub.strip("/").split("/") if s]
        parts = [p for p in parts if p]
        page_path = "/" + "/".join(parts)
        title = (parts[-1] if parts else "Home").lstrip(":")
    # 3. Nuxt: pages/**/*.vue
    elif norm.endswith(".vue") and ("/pages/" in f"/{norm}"):
        sub = re.sub(r"^.*?pages/", "", norm)[:-4]
        raw_parts = [s for s in sub.strip("/").split("/") if s]
        if raw_parts and raw_parts[-1] == "index":
            raw_parts = raw_parts[:-1]
        parts = [_norm_seg(s) for s in raw_parts]
        parts = [p for p in parts if p]
        page_path = "/" + "/".join(parts)
        title = (parts[-1] if parts else "Home").lstrip(":")

    if not page_path:
        return []
    tm = re.search(r"<title[^>]*>([^<]{1,60})</title>|\btitle\s*:\s*[\"']([^\"']{1,60})[\"']", text)
    if tm:
        title = (tm.group(1) or tm.group(2) or title).strip()
    return [
        {
            "kind": "page",
            "path": page_path,
            "title": title,
            "menu_group": "",
            "menu_code": "",
            "line": 1,
        }
    ]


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
    for rel, xml_path in _iter_xml_files(repo, excludes):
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

        # SQL / ORM tables (includes Rust/Ruby/PHP/C#/Prisma/SQL DDL)
        if suffix in (".py", ".java", ".kt", ".go", ".ts", ".js", ".mjs", ".cjs", ".sql", ".rs", ".rb", ".php", ".cs", ".prisma"):
            tbls = extract_sql_tables(text, strict_sql_context=(suffix not in (".sql", ".prisma")), file_path=f)
            for tbl, ops in tbls.items():
                file_tables[f][tbl].update(ops)

        # Python extraction (real Python AST for 100% accuracy on nested decorators)
        if suffix == ".py":
            mount_pfx = _resolve_py_mount(f)
            py_eps, py_deps, py_sts = _extract_python_ast_routes(text, f, api_global_prefix, mount_prefix=mount_pfx)
            entries[f].extend(py_eps)
            depends_edges.extend(py_deps)
            file_statuses[f].update(py_sts)

        # Java / Kotlin extraction (supports multi-class files, Spring Boot, JAX-RS, GraphQL & async jobs)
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
            entries[f].extend(_extract_graphql_entries(f, text, suffix))
            entries[f].extend(_extract_async_jobs(text, suffix))

        # Go extraction (Gin / Echo / Fiber / Chi / net/http + Group prefixes + cron jobs)
        elif suffix == ".go":
            entries[f].extend(_extract_go_routes(text))
            entries[f].extend(_extract_async_jobs(text, suffix))

        # Rust extraction (Axum / Actix-web / Rocket + status enums)
        elif suffix == ".rs":
            rs_eps, rs_sts = _extract_rust_routes(text)
            entries[f].extend(rs_eps)
            file_statuses[f].update(rs_sts)

        # Ruby / Rails routes extraction
        elif suffix == ".rb":
            if "routes" in Path(f).stem.lower() or "Rails.application.routes" in text:
                entries[f].extend(_extract_ruby_routes(text))

        # PHP / Laravel / Symfony routes extraction
        elif suffix == ".php":
            entries[f].extend(_extract_php_routes(text))

        # C# / ASP.NET Core routes & status enums extraction
        elif suffix == ".cs":
            cs_eps, cs_sts = _extract_csharp_routes(text)
            entries[f].extend(cs_eps)
            file_statuses[f].update(cs_sts)

        # GraphQL SDL files (.graphql / .gql)
        elif suffix in (".graphql", ".gql"):
            entries[f].extend(_extract_graphql_entries(f, text, suffix))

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
            entries[f].extend(_extract_graphql_entries(f, text, suffix))
            entries[f].extend(_extract_async_jobs(text, suffix))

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

            # tRPC client calls: trpc.orders.create.useMutation() -> /trpc/orders.create
            for tm in TRPC_CALL.finditer(text):
                proc_path = tm.group(1)
                op = tm.group(2)
                entries[f].append(
                    {
                        "kind": "call",
                        "method": "POST" if "mutat" in op.lower() else "GET",
                        "path": f"/trpc/{proc_path}",
                        "handler": _enclosing_js_function(text, tm.start()),
                        "line": line_no(text, tm.start()),
                    }
                )

            # File-based frontend pages (Next.js App Router, Nuxt, SvelteKit)
            entries[f].extend(_extract_filebased_pages(f, text))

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
