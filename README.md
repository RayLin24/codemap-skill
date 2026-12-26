# codemap

> 全栈代码图谱与业务调用链说明书生成器（Agent Skill + 本地静态分析 CLI）

`codemap` 是一个面向 AI 编程助手（Claude Code / Cursor / Codex 等）与开发者的**本地确定性代码图谱技能**。它先用本地静态语法树引擎（`graphifyy`）与全栈规则提取器梳理项目结构，再由 AI 分模块读源码、编写通俗易懂的中文业务精讲 JSON，最终单源编译出 Markdown 手册与零依赖离线交互式网页看板 `codemap.html`。

## 核心特性

1. **本地离线静态建图 + 幽灵边清洗**：基于 `uvx graphifyy[sql]==0.9.102` 提取 AST，并通过 Import 作用域门控（Import-Scope Gated Call Filtering）过滤同名函数误连（如 `run()`、`load()`、`save()`）。
2. **前后端全栈自动联动**：自动配对同工作区下的前后端仓库（如 `*-web` + `*-api`，或通过 `--frontend` / `--backend` 手动指定），解析 Vue/React 嵌套路由与 axios/fetch 请求，打通「前端页面 → 接口 → Service → Repository → 数据库表」。
3. **单源双交付**：所有模块精讲存放在 `.codemap/narrative/<feature_key>.json`，通过 `render` 一键生成：
   - `.codemap/MODULES.md`（全局模块地图导读）
   - `.codemap/flows/<feature_key>.md`（单模块流程、规则、状态流转与库表说明）
   - `.codemap/codemap.html`（单文件离线交互看板，支持搜索与点击跳转编辑器源码行）
4. **零 Git 污染**：默认将 `.codemap/` 写入 `.git/info/exclude`（不修改项目 `.gitignore`）。

---

## 目录结构

```text
codemap/
├── SKILL.md                  # Agent 技能主指令（工作流路由与写作规范）
├── reference.md              # CLI 参数、Narrative JSON Schema 与排障参考
├── README.md                 # 本说明文档
├── CHANGELOG.md              # 版本变更记录
├── CONTRIBUTING.md           # 贡献指南与质量门禁说明
├── THIRD_PARTY_NOTICES.md    # 第三方依赖与图标署名说明
├── manifest.json             # 技能清单与兼容边界描述
├── scripts/
│   ├── codemap.py            # CLI 入口：analyze / render / init / diff / export / prompt / tables / endpoints / serve / list / search / stats / check / clean / trace / impact / status / validate / scaffold / doctor / map / register-ide
│   ├── config.py             # .codemap.json / .codemap.toml 项目配置加载、校验与起始配置生成
│   ├── callgraph.py          # 幽灵边清洗、模块切分、耦合度/健康度评分、架构异味检测与全栈关联
│   ├── extractors.py         # Python / Java / Kotlin / TS / JS / Go / Rust / Ruby / PHP / C# / GraphQL / 异步任务 / Prisma / Alembic / SQL DDL 提取
│   ├── render.py             # MODULES.skeleton.md / MODULES.md / flows/*.md / CODEMAP_BUNDLE.md / codemap.html 编译
│   ├── export.py             # 快照 Diff、OpenAPI 3.0.3 / DOT / Mermaid / CSV / SARIF 2.1.0 / Markdown Bundle 与子 Agent 提示词包导出
│   ├── validator.py          # narrative/*.json 结构、语法块平衡、符号/库表落点、去术语防幻觉校验与 0–100 质量评分
│   ├── scaffold.py           # 基于 codemap.json 生成带真实行号、异步任务/GraphQL 与规则/术语提示的草稿骨架
│   ├── doctor.py             # 运行环境、内置资源与可选目标仓库（含配置/快照/三栏图）自检诊断
│   ├── xfg_map.py            # 从 codemap.json / narrative / git diff 生成三栏图 JSON（含异步任务/GraphQL 与超时保护）
│   └── open_jetbrains.py     # 跨平台 8 款 JetBrains IDE 定位、--list-schemes / --check、Linux .desktop 生成与 Windows URI 协议注册
├── templates/
│   └── viewer_template.html  # 离线交互式网页看板模板（零外部 CDN，Ctrl+K 命令面板、健康度仪表盘、层级/模块依赖 SVG、SVG 缩放导出、模块收藏、未匹配路由审计、紧凑密度、打印/PDF）
├── vendor/xfg-coding-map/    # 三栏图引擎（MIT，作者 xiaofuge；见 NOTICE）
├── examples/
│   └── toy-fullstack/        # 虚构玩具示例（用于演示与验证）
└── tests/
    ├── run_all.py            # 统一测试与清单/模板完整性校验入口（支持 --fast）
    ├── security_boundaries_test.py # 路径穿越 / XSS / Git Ref / IDE URI 安全边界测试
    ├── improvements_test.py  # Monorepo 变更检测、CLI 查询、校验器与渲染回归测试
    ├── round2_enhancements_test.py # 提取器、doctor/scaffold、JSON 输出、打印/过期标记与 xfg 回归测试
    ├── round3_100_test.py    # v1.2.0 百项改进回归测试
    ├── round4_100_test.py    # v1.3.0 百项改进全量回归测试（多语言/配置/导出/Diff/健康度/CLI/安全/看板/IDE）
    ├── smoke_test.py         # 基于玩具示例的端到端冒烟测试
    └── xfg_map_test.py       # 三栏图 S1–S5 与上游校验器端到端测试
```

---

## 安装与依赖

### 1. 环境依赖

- **Python 3.10+**（`scripts/` 下所有脚本仅使用 Python 标准库，无需 `pip install` 第三方包）。
- **Node.js**（仅三栏图 `map` / `render --map`）：用于运行 vendored `build-map.mjs`。渲染验收另需 Node 22+ 与本机 Chrome。
- **`uvx`（`uv` 工具链）**：仅 `analyze` 在未传 `--skip-graphify` 时需要，用于拉起固定版本 `graphifyy[sql]==0.9.102`（Apache-2.0）进行本地 AST 提取：
  - Windows：`winget install astral-sh.uv`
  - macOS / Linux：`curl -LsSf https://astral.sh/uv/install.sh | sh`
- **Git（可选）**：用于自动写入 `.git/info/exclude` 与 `status` / `sync` 增量变更检测。

### 2. 作为 Agent Skill 安装

将本仓库目录（或其核心技能目录）复制到你的 Agent 技能目录，例如：
- Claude Code：`~/.claude/skills/codemap`
- 通用 Agent 目录：`~/.agents/skills/codemap`

安装后在对话中使用 `/codemap` 或直接要求助手梳理代码图谱与调用链即可触发 `SKILL.md`。

---

## 快速开始（CLI）

```bash
# 0. 查看版本、检查环境/仓库诊断，并可选生成项目配置文件 .codemap.json
python scripts/codemap.py --version
python scripts/codemap.py doctor [repo] [--config .codemap.json] [--json]
python scripts/codemap.py init /path/to/your-repo [--show] [--force] [--json]

# 1. 静态建图与调用树提取（自动探测同级前后端仓库，并自动归档上次快照到 codemap.prev.json）
python scripts/codemap.py analyze /path/to/your-repo [--config .codemap.json]

# 仅扫描单仓 / 手动指定前后端 / 跳过 AST 重扫
python scripts/codemap.py analyze /path/to/your-repo --single
python scripts/codemap.py analyze /path/to/workspace --frontend /path/to/web --backend /path/to/api
python scripts/codemap.py analyze /path/to/your-repo --skip-graphify

# 1.5 （可选）生成带真实 file:line 锚点的草稿骨架，或导出分批 AI 精讲提示词包
python scripts/codemap.py scaffold /path/to/your-repo [--feature <key>] [--force] [--json]
python scripts/codemap.py prompt /path/to/your-repo [--missing-only] [--batch-size 4] [--json]

# 2. 编译 MODULES.md、flows/*.md、codemap.html（可选 --bundle 同时生成单文件 CODEMAP_BUNDLE.md）
python scripts/codemap.py render /path/to/your-repo [--bundle]

# 3. 快速浏览模块/库表/接口、对比两次分析快照、全局搜索与架构健康度统计
python scripts/codemap.py list /path/to/your-repo [--json]
python scripts/codemap.py tables /path/to/your-repo [关键词] [--json]
python scripts/codemap.py endpoints /path/to/your-repo [--method POST] [--feature leave] [--unmatched] [--json]
python scripts/codemap.py diff /path/to/your-repo [--against old_codemap.json] [--json]
python scripts/codemap.py search "<关键词>" --repo /path/to/your-repo [--limit 20] [--json]
python scripts/codemap.py stats /path/to/your-repo [--json]

# 4. 多格式导出（OpenAPI 3.0.3 / DOT / Mermaid / CSV / SARIF 2.1.0 / Markdown Bundle）与本地安全预览服务
python scripts/codemap.py export /path/to/your-repo --format openapi [--out-file openapi.json]
python scripts/codemap.py export /path/to/your-repo --format mermaid --scope layers
python scripts/codemap.py export /path/to/your-repo --format sarif
python scripts/codemap.py serve /path/to/your-repo [--port 8765] [--check]

# 5. 追踪调用树 & 反向影响面分析（直达受影响接口、异步任务、GraphQL、前端页面与数据库表）
python scripts/codemap.py trace "<feature_key 或 URL 片段>" --repo /path/to/your-repo [--tables-only] [--json]
python scripts/codemap.py impact "<符号名 或 文件::符号>" --repo /path/to/your-repo --depth 4 [--json]

# 6. 查看覆盖度/健康度、校验精讲质量分、执行 CI 组合门禁或清理可再生缓存（保留 narrative/）
python scripts/codemap.py status /path/to/your-repo [--json]
python scripts/codemap.py validate /path/to/your-repo [--strict] [--json]
python scripts/codemap.py check /path/to/your-repo [--strict] [--json]
python scripts/codemap.py clean /path/to/your-repo [--graphs] [--xfg] [--dry-run] [--json]

# 7. 查看/注册 8 款 JetBrains IDE 协议与可选三栏代码地图（不替换 codemap.html）
python scripts/codemap.py register-ide --list [--json]
python scripts/codemap.py render /path/to/your-repo --map
python scripts/codemap.py map /path/to/your-repo --scenario s1 --feature leave [--json]
python scripts/codemap.py map /path/to/your-repo --scenario s2 --baseline v1.2.0
python scripts/codemap.py map /path/to/your-repo --scenario s4 --baseline origin/main
```

---

## 兼容范围与已知边界

- **支持技术栈（静态规则增强）**：
  - **Python**：FastAPI / Flask / Django / Litestar / DRF / Tornado（含 `include_router` / Django `include` 挂载、`Annotated[T, Depends(...)]`、`add_api_route`），SQLAlchemy / Django ORM / SQLModel / Tortoise / Peewee，Celery / APScheduler 任务、Strawberry GraphQL 与 Alembic 迁移。
  - **Java / Kotlin**：Spring Boot 多模块（含 `@Scheduled` / `@KafkaListener` / `@RabbitListener` / `@QueryMapping`）、JAX-RS、Kotlin 同目录包调用保留、`Service -> ServiceImpl` 穿透、MyBatis / JPA 表读写。
  - **TypeScript / JavaScript / Vue / React / Svelte / Next.js / Nuxt / SvelteKit / NestJS / Express / Fastify / Hono**：嵌套/JSX/`createBrowserRouter` 与文件式页面路由、API 路由与 Express/Fastify/Hono/NestJS、axios/`fetch`/`$fetch`/`ky`/tRPC、NestJS `@Cron`/`@Query`/BullMQ、Prisma `schema.prisma` / Drizzle / Mongoose / TypeORM / SQL DDL。
  - **Go**：Gin / Echo / Fiber / Chi / `net/http`（含 `r.Group()` 与同包目录调用保留）、GORM `TableName()`、`robfig/cron` / `asynq`。
  - **Rust / Ruby / PHP / C# & GraphQL**：Rust Axum/Actix-web/Rocket + Diesel/SeaORM；Ruby on Rails `routes.rb` + ActiveRecord；PHP Laravel/Symfony + Eloquent；C# ASP.NET Core / Minimal API + EF Core；GraphQL SDL (`.graphql`/`.gql`) 与 `.sql` DDL。
- **静态分析边界**：动态反射、运行时事件总线、高度封装的动态 SQL 或跨服务 RPC 调用无法仅凭静态 AST 完全识别，需在精讲阶段人工/Agent 读源码核实。
- **跨平台边界**：
  - 全部 CLI 命令支持 Windows / macOS / Linux（AST 子进程超时可通过 `CODEMAP_AST_TIMEOUT` 或 `.codemap.json` 配置，三栏图超时可通过 `CODEMAP_XFG_TIMEOUT` 配置）。
  - `codemap.html` 为单文件离线网页，零外部 CDN 依赖；支持 `Ctrl+K`/`Cmd+K` 命令面板、架构健康度仪表盘与快照 Diff 横幅、可交互模块/层级依赖 SVG（支持缩放与 SVG 下载）、模块收藏、未匹配前后端路由子标签、异步任务与 GraphQL 卡片、紧凑阅读密度切换、离线导出总览/单模块 Markdown 与打印/导出 PDF。
  - `register-ide` 支持 8 款 JetBrains IDE 协议（`pycharm://`、`webstorm://`、`idea://`、`goland://`、`rider://`、`rustrover://`、`phpstorm://`、`rubymine://`），支持 `--list` / `--schemes` / `--json`；Linux 可用 `python scripts/open_jetbrains.py --print-desktop <scheme>` 生成 `.desktop` 注册文件。

---

## 示例与验证

本仓库自带一套**完全虚构的玩具全栈示例**（[`examples/toy-fullstack/`](examples/toy-fullstack/README.md)，迷你请假审批系统），以及统一测试入口 [`tests/run_all.py`](tests/run_all.py)：

```bash
# 运行全部检查（清单/模板 JS 语法检查 + 全部单元测试 + smoke_test + xfg_map_test）
python tests/run_all.py

# 无 uvx 环境仅跑快速单元测试与完整性检查
python tests/run_all.py --fast
```

也可以单独运行各个专项测试脚本：

- [`tests/smoke_test.py`](tests/smoke_test.py)：真实 `uvx graphifyy` 扫描、`.git/info/exclude` 零污染、`render`、`trace`、`impact`、`status` 与 `--skip-graphify`。
- [`tests/xfg_map_test.py`](tests/xfg_map_test.py)：三栏图 S1–S5 与手写 JSON 校验（需 Node + `uvx`）。
- [`tests/security_boundaries_test.py`](tests/security_boundaries_test.py)、[`tests/improvements_test.py`](tests/improvements_test.py)、[`tests/round2_enhancements_test.py`](tests/round2_enhancements_test.py)、[`tests/round3_100_test.py`](tests/round3_100_test.py) 与 [`tests/round4_100_test.py`](tests/round4_100_test.py)：无需 `uvx` 的安全边界与全栈能力回归测试。

---

## 许可证

本项目采用 [Apache License 2.0](LICENSE) 开源发布。

- 版权所有 © 2026 Ray Lin
- 完整条款见根目录 [`LICENSE`](LICENSE)
- 第三方组件与图标署名见 [`NOTICE`](NOTICE) 与 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)
