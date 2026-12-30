---
name: design-principles
description: >-
  在 codemap-skill 做方案二选一时使用：裁决 AST/正则提取精度与跨语言泛化、幽灵边与
  impact 查询准确性、三栏图与离线 viewer 便携性、stdlib 零依赖、Git 零污染和安全边界。
  每次做方案选择时，必须在回复末尾写明「哪条原则改变了哪个决定」，没改变决定不算生效。
---

# 设计原则（codemap-skill）

**硬规则：每次做方案选择时，必须在回复末尾写明「哪条原则改变了哪个决定」，没改变决定不算生效。**

本仓库是 Agent Skill + 本地静态分析 CLI（当前 `manifest.json` 版本 `1.3.0`）。核心路径是：`uvx graphifyy[sql]==0.9.102` 抽 AST → `scripts/callgraph.py` 清洗幽灵边并切模块 → `scripts/extractors.py` 抽路由/表/任务 → Agent 写 `.codemap/narrative/*.json` → `scripts/render.py` 编译 `MODULES.md` / `flows/*.md` / 单文件 `codemap.html`。可选三栏图走 `scripts/xfg_map.py` + `vendor/xfg-coding-map/`，不替换主看板。

下列原则只裁决产品与架构取舍。缩进、行宽、命名交给 `ruff` / `mypy` / `tests/run_all.py`。

## 冲突时的优先级（高 → 低）

1. **P1 安全边界** 压过一切功能便利。
2. **P2 宁可漏边，不可造假边** 压过「多识别几个调用」。
3. **P3 查询规则必须与建图同一套** 压过 impact 单独放宽。
4. **P4 有真 AST 就不用正则** 压过「全语言统一正则更省事」。
5. **P5 scripts/tests 只许标准库** 压过引入解析器/序列化库换精度。
6. **P6 主看板与三栏图分轨、离线可打开** 压过「合成一个更炫的 viewer」。
7. **P7 分析产物不得污染目标仓 Git** 压过「改 .gitignore 更省事」。
8. **P8 精讲只写读过的源码** 压过「先把模块数写满」。

低优先级原则不得推翻高优先级原则。例如：为了多语言覆盖（P5 允许的 regex 扩展）也不能放宽 XSS/路径穿越（P1）。

---

## P1 安全边界不可为功能让路

**优先选：** 拒绝越界路径、拒绝执行不可信 HTML、拒绝把 git ref / IDE URI 当命令参数、对写入 HTML 的仓库文本做转义。

**明确拒绝：**
- 用 `eval` / `new Function` 解析三栏图 MAP-DATA。
- slug、`--out-file`、`serve` 路径逃出约定目录。
- `--baseline` / `--current` 把以 `-` 开头的字符串直接交给 `git diff`。
- `pycharm://` 等协议对路径二次 `unquote`，或对 UNC 路径先 `stat`。
- 为了「校验更完整」去执行待检查 HTML 里的脚本。

**仓库实证：**
- PR #3 / `4b59173`：`tests/security_boundaries_test.py` 覆盖 slug 穿越、XSS、`validate-map.js` 不执行、git ref、JetBrains URI。
- `scripts/xfg_map.py` 要求 slug 匹配安全模式且落在 `.codemap/xfg/`。
- `vendor/xfg-coding-map/scripts/validate-map.js` 只解析 JSON/数据字面量（见 `vendor/xfg-coding-map/ATTRIBUTION.md`）。
- `vendor/xfg-coding-map/assets/code-map-template.html` 使用 `securityLevel: 'strict'`。
- `scripts/codemap.py` 的 `_validate_export_out_path`、`_resolve_safe_serve_path`；`scripts/config.py` 的 `resolve_safe_repo_path`；`scripts/open_jetbrains.py` 的 URI 硬化。

## P2 宁可漏边，不可造假边

**优先选：** 跨文件调用必须有 Import 作用域或同包/同目录依据；同名短函数（`run`/`load`/`save`/`get`）默认当幽灵边剪掉。动态反射、事件总线、运行时拼 SQL 标成静态分析边界，留给精讲阶段读源码。

**明确拒绝：**
- 仅因两个文件都有 `run()` 就连一条调用边。
- 为了提高「调用覆盖率」关闭 `is_ghost_cross_file_call`。
- 把静态引擎没看见的 RPC/反射写成已经提取到的边。

**仓库实证：**
- `scripts/callgraph.py` 文件头：「Import-Scope Gated Call Filtering」；`AMBIGUOUS_FUNC_NAMES`；`is_ghost_cross_file_call()`（约 699–724 行）。
- `analyze_single_repo` 统计 `pruned_ghost_edges`。
- README「静态分析边界」写明反射/事件总线/动态 SQL 不能只靠 AST。
- 玩具冒烟：`tests/smoke_test.py` 要求全栈配对后 `matched_routes=3`、能追到 `leave_requests`，而不是「边越多越好」。

## P3 `trace` / `impact` 必须与 `analyze` 共用剪枝

**优先选：** 影响面查询走与建图相同的幽灵边规则，并补上 FastAPI `Depends` 与 Java `implements_bridge`。种子文件要计入影响面。

**明确拒绝：**
- `query_impact` 使用更松的邻接表，「先多报几个调用方再人工筛」。
- 分析剪掉的跨目录 `EXTRACTED` 边，在 impact 里又加回来。
- `.get` 与 `get` 当成两个无关符号，导致歧义名漏剪。

**仓库实证：**
- `scripts/callgraph.py` 中 `query_impact()` 注释写明 reverse adjacency uses the same ghost-edge rules as `analyze_single_repo`。
- `symbol_label()` 统一 `rstrip("()").lstrip(".")`。
- PR #4 未合入；PR #6 / `f9b9634` 在 v1.3.0 上重做对齐，测试见 `tests/test_residual_gaps.py` 的 `QueryImpactAlignmentTests`。

## P4 能用真 AST 就不用正则；没有 stdlib 解析器的语言才用可失败的 regex

**优先选：** Python 路由、`include_router` 挂载、`Depends`、`AnnAssign` 走 `ast.parse` / `ast.walk`。语法错误时返回空结果，不让第三方残缺文件把分析打死。Java/Kotlin/Go/TS/Rust/Ruby/PHP/C# 在保持 stdlib 的前提下用 regex + 括号匹配，并用夹具锁行为。

**明确拒绝：**
- Python 路由退回纯正则，导致嵌套装饰器、`router: APIRouter = APIRouter(...)`、`@app.get("/health")` 串前缀再次出错。
- 为 Java/TS 引入需 `pip install` 的解析器，只为少写几条 regex。
- 新语言提取器不处理畸形输入、不写正/负例测试。

**仓库实证：**
- `scripts/extractors.py`：`_extract_python_ast_routes()`（约 882 行起）与 `_collect_py_router_mounts()`（约 1320 行起）使用 `ast.parse`；`SyntaxError` 时跳过。
- 同文件对 `.java` / `.kt` 走 `JAVA_CLASS_DECL` 等 regex；v1.3.0 用 regex 扩展 Rust/Ruby/PHP/C#（`092e50f`，`tests/round4_100_test.py`）。
- PR #6：嵌套 `include_router` 合成 `/api/v3/users/{user_id}`；`AnnAssign` 识别 `APIRouter`。
- `CONTRIBUTING.md`：提取器必须能扛畸形/半截源文件。

## P5 `scripts/` 与 `tests/` 只许 Python 3.10+ 标准库

**优先选：** 运行时第三方能力只通过可选子进程：`uvx` 拉起**钉死版本**的 `graphifyy[sql]==0.9.102`、`git`、三栏图所需的 `node`。TOML 在 3.11+ 用 `tomllib`，3.10 用自带 fallback。

**明确拒绝：**
- `pip install` 进技能运行路径（包括 `requests`、`pydantic`、`tree-sitter`、`pyyaml`）。
- 把 `graphifyy` 改成未钉版本的 latest。
- 把 `GRAPHIFY_BACKEND` 设成会向外发请求的后端（当前 `build_graphify_ast` 固定 `GRAPHIFY_BACKEND=none`）。

**仓库实证：**
- `CONTRIBUTING.md` 第 1 条；`README.md`「仅使用 Python 标准库」；`manifest.json` `runtime_dependencies`。
- `scripts/callgraph.py`：`GRAPHIFY_SPEC = "graphifyy[sql]==0.9.102"`。
- `scripts/config.py`：stdlib `tomllib` + 3.10 fallback。
- CI `.github/workflows/ci.yml` 在 3.10 与 3.12 上跑 `python tests/run_all.py --fast`。

## P6 主看板与三栏图分轨；打开方式必须离线

**优先选：**
- 主交付是单文件 `templates/viewer_template.html` → `.codemap/codemap.html`：搜索、`Ctrl+K`、跳转源码、折行全景/横向泳道。模板内禁止 `http(s)://` 脚本/样式。
- 三栏图是附加命令 `map` / `render --map`，引擎 vendored，生成只替换 MAP-DATA，不改引擎。HTML 与同级 `vendor/mermaid.min.js` 一起拷贝。
- `file://` 下 `localStorage` 抛错时页面仍可用。

**明确拒绝：**
- 用 xfg 三栏图替换或删掉现有 `codemap.html`。
- 给主 viewer 加 CDN 上的 Mermaid/字体/图标。
- 为三栏图去改上游引擎的交互，而不是改 `scripts/xfg_map.py` 适配器。
- S4 自动写出「建议合并」。

**仓库实证：**
- PR #1 / `b9e6cd8`：只改 `templates/viewer_template.html`，SVG 泳道换成 HTML 卡片 +「折行全景 / 横向泳道」（模板约 2855–2856 行）。
- PR #2 / `ef7bd66`：新增三栏图，正文写明 existing `codemap.html` viewer is unchanged。
- `tests/run_all.py` 检查 viewer 无外部 `http(s)`，并在有 Node 时 `node --check`。
- `tests/xfg_map_test.py` 断言 `src="./vendor/mermaid.min.js"` 且 `'src="http'` 不出现。
- `reference.md`「三栏代码地图」：S3 标明目标态草稿；S4 末站是评审清单。
- PR #6：`localStorage` 包在 try/catch，避免白屏（`templates/viewer_template.html` 约 1243 行）。

## P7 分析产物不得污染目标仓的 Git 跟踪状态

**优先选：** 默认把 `.codemap/` 写入 `.git/info/exclude`（含 worktree / monorepo 子目录）。`clean` 只删可再生缓存，保留 `narrative/`。

**明确拒绝：**
- 修改目标仓已跟踪的 `.gitignore`。
- 把 `.codemap/` 做成需要提交的文档目录（除非用户明确要求且另开决策）。
- `clean` 顺手删掉人工/Agent 写好的精讲 JSON。

**仓库实证：**
- `scripts/callgraph.py` `ensure_git_exclude()`。
- `tests/smoke_test.py`：analyze 之后 `git status --short` 必须为空，且 exclude 含 `.codemap/`。
- `SKILL.md`：「绝不修改 `.gitignore`，绝不污染 `git status`」。
- 本仓自己的 `.gitignore` 含 `.codemap/`，那是技能仓本地忽略，不是去改用户项目。

## P8 静态骨架可以缺，精讲不可以编

**优先选：** 文件、行号、函数名、接口路径、表名、数字必须来自 `codemap.json` 骨架或实际读过的源码。业务说明用大白话；标识符只放在 `code` / `key_steps` / 表字段。`scripts/validator.py` 负责拦幻觉行号、孤儿 JSON、术语泄漏。

**明确拒绝：**
- 没读 Service 就填写超时、重试次数、表读写。
- 在 `one_liner` / `flow[].desc` 里堆函数名和路径，绕过「说人话」铁律。
- 用 scaffold 草稿（`"_draft": true`）直接当正式精讲渲染交差。

**仓库实证：**
- `SKILL.md` 写作铁律第 1–2 条。
- `scripts/validator.py`：符号落点、路径穿越、代码标识符泄漏、draft/TODO 检查、`quality_score`。
- `examples/toy-fullstack/sample-narratives/leave.json` 与 `tests/improvements_test.py` 的 strict 校验。
- `SKILL.md` 自查：`check --strict` 要求无残留 `DRAFT_NARRATIVES`。

---

## 使用方式

遇到「要不要加依赖 / 要不要连这条边 / 要不要换 viewer / 要不要改用户 .gitignore / 要不要为 impact 放宽规则」这类分歧时：

1. 先对 P1–P8 逐条看是否命中。
2. 多条同时命中时按上文优先级取舍。
3. 回复末尾用固定句式列出实际生效的条目，例如：`P6 改变了决定：三栏图做成 map 附加命令，保留 codemap.html。`
4. 若写不出「改变了哪个决定」，视为原则未生效，重新裁决。
