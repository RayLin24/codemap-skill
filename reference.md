# codemap 参考手册

## CLI 命令总览

脚本路径：`<skill-dir>/scripts/codemap.py`（将 `<skill-dir>` 替换为本技能实际安装目录，例如 `~/.claude/skills/codemap` 或 `~/.agents/skills/codemap`）。

```bash
# 0. 查看版本号、检查本机/目标仓库诊断，并可选生成 .codemap.json 配置文件
python "<skill-dir>/scripts/codemap.py" --version
python "<skill-dir>/scripts/codemap.py" doctor ["<仓库路径>"] [--out "<目录>"] [--config "<配置>"] [--json]
python "<skill-dir>/scripts/codemap.py" init "<仓库路径>" [--show] [--force] [--json]

# 1. 静态建图、幽灵边清洗、前后端自动配对、提取调用树与库表（自动归档上次快照到 codemap.prev.json）
python "<skill-dir>/scripts/codemap.py" analyze "<仓库路径>" [--config "<配置>"]

# 仅单仓分析 / 手动配对前后端 / 跳过 AST 重扫
python "<skill-dir>/scripts/codemap.py" analyze "<仓库路径>" --single
python "<skill-dir>/scripts/codemap.py" analyze "<主目录>" --frontend "<前端路径>" --backend "<后端路径>"
python "<skill-dir>/scripts/codemap.py" analyze "<仓库路径>" --skip-graphify

# 1.5 生成草稿骨架，或导出分批 AI 子 Agent 精讲提示词包
python "<skill-dir>/scripts/codemap.py" scaffold "<仓库路径>" [--feature <key>] [--force] [--json]
python "<skill-dir>/scripts/codemap.py" prompt "<仓库路径>" [--feature <key>] [--batch-size 4] [--missing-only] [--json]

# 2. 合并 narrative/*.json 编译 MODULES.md、flows/*.md、codemap.html（可选 --bundle 生成 CODEMAP_BUNDLE.md）
python "<skill-dir>/scripts/codemap.py" render "<仓库路径>" [--config "<配置>"] [--bundle]

# 3. 架构盘点、快照对比、多格式导出与本地安全预览服务
python "<skill-dir>/scripts/codemap.py" list "<仓库路径>" [--json]
python "<skill-dir>/scripts/codemap.py" tables "<仓库路径>" ["<表或模块过滤>"] [--json]
python "<skill-dir>/scripts/codemap.py" endpoints "<仓库路径>" [--method GET] [--feature <key>] [--unmatched] [--json]
python "<skill-dir>/scripts/codemap.py" diff "<仓库路径>" [--against "<旧codemap.json>"] [--json]
python "<skill-dir>/scripts/codemap.py" export "<仓库路径>" --format openapi|dot|mermaid|csv|sarif|bundle [--scope features|layers|tables] [--csv-kind features|endpoints|tables] [--out-file "<路径>"]
python "<skill-dir>/scripts/codemap.py" serve "<仓库路径>" [--host 127.0.0.1] [--port 8765] [--check] [--json]
python "<skill-dir>/scripts/codemap.py" search "<关键词>" --repo "<仓库路径>" [--limit 20] [--json]
python "<skill-dir>/scripts/codemap.py" stats "<仓库路径>" [--json]

# 4. 导出调用树 & 反向追踪改动爆炸半径（含后端接口、异步任务、GraphQL、前端页面与数据库表）
python "<skill-dir>/scripts/codemap.py" trace "<feature_key 或 URL 片段>" --repo "<仓库路径>" [--limit 5] [--max-lines 14] [--tables-only] [--json]
python "<skill-dir>/scripts/codemap.py" impact "<符号名 或 文件::符号>" --repo "<仓库路径>" --depth 4 [--json]

# 5. 检查图谱覆盖度、校验精讲质量分、执行 CI 门禁、清理缓存或管理 8 款 JetBrains IDE 协议
python "<skill-dir>/scripts/codemap.py" status "<仓库路径>" [--json]
python "<skill-dir>/scripts/codemap.py" validate "<仓库路径>" [--strict] [--json]
python "<skill-dir>/scripts/codemap.py" check "<仓库路径>" [--strict] [--json]
python "<skill-dir>/scripts/codemap.py" clean "<仓库路径>" [--graphs] [--xfg] [--dry-run] [--json]
python "<skill-dir>/scripts/codemap.py" register-ide [--list] [--schemes pycharm,rustrover] [--uninstall] [--json]
```

## 项目配置文件（`.codemap.json` / `.codemap.toml`）

在仓库根目录放置 `.codemap.json`、`.codemap.toml` 或 `.codemap/config.json`（可用 `codemap init` 一键生成），无需每次命令行重复传参（命令行显式参数优先级高于配置文件）：

```json
{
  "single": false,
  "frontend": "../my-app-web",
  "backend": "../my-app-api",
  "extra_excludes": ["generated", "migrations/legacy"],
  "no_default_excludes": false,
  "max_files": 5000,
  "ast_timeout": 300,
  "default_ide": "auto",
  "proxy_prefixes": ["/api", "/gateway"],
  "noise_symbols": ["trace_ctx", "audit_noop"],
  "feature_aliases": {
    "leave_v2": "leave"
  },
  "menu_groups": {
    "leave": "人事管理"
  }
}
```

## Narrative JSON Schema

### 1. 全局总览 `.codemap/narrative/_overview.json`

```json
{
  "title": "请假与考勤审批系统（示例全栈代码图谱）",
  "summary": "3 到 5 句大白话总览：系统给谁用、解决什么核心业务问题、前端和后端怎么配合、核心数据流怎么跑。",
  "tech_stack": ["Vue 3", "TypeScript", "FastAPI", "Python", "PostgreSQL", "Redis"],
  "layer_descriptions": {
    "src/views": "全部前端页面与交互弹窗，按业务菜单分目录，用户点击操作从这里发起。",
    "app/api": "后端 HTTP 接口入口层，负责鉴权、参数校验，然后把请求转交 Service 层。",
    "app/services": "核心业务编排层，串联校验、规则计算和数据库读写。",
    "app/repositories": "数据持久化层，负责拼装 SQL 读写数据库表。"
  },
  "findings": [
    {
      "title": "发现标题（如循环依赖 / 超大文件 / 历史两版本并存）",
      "detail": "具体文件位置、为什么值得注意及建议。"
    }
  ]
}
```

### 2. 单模块通俗精讲 `.codemap/narrative/<feature_key>.json`

所有给人读的文字字段（`one_liner`、`tldr`、`example`、`flow` 里的 `title/desc/why/question/yes/no`、`rules`、`pitfalls`、`glossary`、`story`、`state_machine.states[].desc`、`tables[].desc`）都按 SKILL.md 写作铁律第 2 条写：不用术语，不出现函数名/字段名/表名/接口路径。代码位置只放在 `code` 里。

#### 2.1 业务视角（页面默认展示，必填）

```json
{
  "zh_name": "请假申请与审批",
  "menu_group": "人事管理",
  "roles": "普通员工、部门主管",
  "one_liner": "一句话（≤ 50 字）：员工提交请假单，系统检查剩余额度后交给主管批复。",
  "tldr": [
    "干什么的：让员工在线请假，主管直接通过或退回，并自动扣减可用假期。",
    "怎么用：选假期类型 → 填起止时间与原因 → 提交申请 → 等主管审核 → 查看结果。",
    "记住这一点：提交后会先占住对应假期天数，被退回时会自动退回额度。"
  ],
  "example": "比如员工小王想下周一请 1 天年假。\n他在请假页选「年假」、填好日期和理由点提交，系统查到他还剩 5 天就建单成功。\n主管打开待办点「同意」后，单据变成已通过，小王剩余年假更新为 4 天。",
  "flow": [
    {
      "actor": "user",
      "actor_label": "员工",
      "title": "填写并提交请假单",
      "desc": "员工选择假期类型和起止日期，填好说明后点提交，页面把申请发给后台。",
      "why": "提交前先做格式检查，减少无效请求。",
      "code": [
        { "symbol": "handleSubmit", "file": "src/views/leaves/LeavePage.vue", "line": 42, "repo": "fe", "note": "表单提交按钮" },
        { "symbol": "create_leave", "file": "app/api/routes/leave.py", "line": 22, "repo": "be", "note": "接收新建请求" }
      ]
    },
    {
      "kind": "decision",
      "question": "剩余假期天数够不够？",
      "yes": "保存请假单，状态设为待审批。",
      "no": "直接拦截并提示「可用天数不足」。",
      "yes_label": "是",
      "no_label": "否",
      "why": "避免超额请假后再人工撤单。",
      "code": [{ "symbol": "submit_leave", "file": "app/services/leave_service.py", "line": 31, "repo": "be" }]
    },
    {
      "kind": "loop",
      "title": "逐条刷新审批状态",
      "desc": "如果有多条待审批记录，主管可以逐条点同意或退回。",
      "steps": [
        { "actor": "user", "actor_label": "主管", "title": "批复请假单", "desc": "主管查看原因后点击同意，系统记录结果并通知员工。", "code": [] }
      ]
    }
  ],
  "rules": [
    { "title": "余额不足直接拦截", "desc": "申请天数大于当前可用假期时，不允许建单。", "code": { "symbol": "submit_leave", "file": "app/services/leave_service.py", "line": 31, "repo": "be" } }
  ],
  "pitfalls": [
    { "title": "重复审批会报错", "desc": "已经同意或退回的单据不能再次审批，系统会直接提示状态已变更。", "code": [] }
  ],
  "glossary": [
    { "term": "可用假期", "plain": "今年还剩下的可以申请休假的天数。" }
  ],
  "story": "（可选，页面默认折叠）4~5 句大白话把整条业务讲完，用 \\n 换行。"
}
```

- `flow[].actor`：`user`（人）/ `system`（系统自动做）/ `ai`（大模型、智能识别）/ `external`（外部网站或服务）。`actor_label` 可选，用来写具体角色名。
- `flow` 节点 `kind` 省略时为普通步骤；`decision` 是判断（两条路），`loop` 是一组重复的步骤（`steps` 里可以再放步骤和判断）。普通步骤会自动编号。
- 一个模块的 `flow` 一般 6~12 个普通步骤，加 1~4 个判断。每步 `code` 挂 1~4 处真实行号，`note` 用几个字说这段代码干什么。
- `rules` 4~8 条，`pitfalls` 2~5 条，`glossary` 3~8 个词；`code` 可以是单个对象或数组。

#### 2.2 技术视角（页面折叠在「技术视角」里，给改代码的人看）

按代码分层列一次请求经过的关键函数，可以出现函数名，但 `plain_desc` 仍然用短句大白话。

```json
{
  "key_steps": [
    {
      "title": "页面提交请假表单",
      "layer": "frontend",
      "plain_desc": "员工在请假页面选择假期类型与天数，点击提交发起创建请假单请求。",
      "symbol": "handleSubmit",
      "file": "src/views/leaves/LeavePage.vue",
      "line": 42,
      "repo": "fe"
    },
    {
      "title": "后端校验额度并落盘建单",
      "layer": "api",
      "plain_desc": "校验申请人身份后交给业务层检查余额，并写入请假记录表。",
      "symbol": "create_leave",
      "file": "app/api/routes/leave.py",
      "line": 22,
      "repo": "be"
    }
  ],
  "sequence_mermaid": "sequenceDiagram\n  participant U as 页面\n  participant API as 后端接口\n  participant SVC as 请假服务\n  participant DB as 数据库\n  U->>API: 提交请假单\n  API->>SVC: 检查可用天数\n  SVC->>DB: 保存待审批记录\n  API-->>U: 返回单号与状态",
  "state_machine": {
    "states": [
      { "code": "pending", "desc": "已提交，等待主管审批" },
      { "code": "approved", "desc": "已同意，额度已扣减" },
      { "code": "rejected", "desc": "已退回，不扣减额度" }
    ],
    "mermaid": "stateDiagram-v2\n  [*] --> pending: 提交请假单\n  pending --> approved: 主管同意\n  pending --> rejected: 主管退回"
  },
  "tables": [
    { "name": "leave_requests", "ops": "R/W", "desc": "请假单记录表：申请人、假期类型、天数、状态和审批人" }
  ],
  "external_deps": ["消息通知服务", "Redis 缓存"]
}
```

> 旧版字段 `business_rules`（字符串数组）和字符串形式的 `pitfalls` 仍能渲染，但新写的模块请用 `rules` / 对象形式的 `pitfalls`。

> `key_steps[].layer` 可选值：`frontend`（前端页面）、`fe_api`（前端接口封装）、`api`（后端路由/Controller）、`service`（业务编排）、`domain`（领域算法/规则）、`db`（仓储/SQL）、`external`（外部服务/LLM）、`core`（基础支撑）。
> `key_steps[].repo` 可选值：全栈模式下填 `"fe"` 或 `"be"`，单仓可省略。

## 静态引擎支持的技术栈特性

- **Python (FastAPI / Flask / Django / Litestar / DRF / Tornado)**：`APIRouter(prefix, tags)`（含位置参数 `APIRouter("/orders")`）、`FastAPI(root_path=...)`、`include_router` / Django `include` 挂载前缀解析、Flask/FastAPI `methods=[...]`、`add_api_route` / `add_url_rule`、Django `urlpatterns`（`path`/`re_path`）、Litestar `@get/@post`、DRF `@api_view`/`@action`/`router.register`、Tornado `URLSpec`、大小写无关全局 `API_V1_STR`/`api_prefix`/`root_path` 拼接、`Depends(...)` 与 `Annotated[T, Depends(...)]` 注入链路、SQLAlchemy / Django ORM / SQLModel / Tortoise / Peewee 表读写、Celery/APScheduler 任务、Strawberry GraphQL、Alembic 迁移与 `AnnAssign`/`Enum`/`Literal` 状态常量识别。
- **Java / Kotlin (Spring Boot + JAX-RS + Maven/Gradle 多模块 + MyBatis / JPA)**：多模块 `*/src/main/java` 与 `*/src/main/kotlin` 源码根识别、多类文件解析、Spring 多路径与多方法数组、`@Scheduled`/`@KafkaListener`/`@RabbitListener`/`@QueryMapping`/`@MutationMapping`、JAX-RS `@Path` + `@GET..@PATCH`、Kotlin `fun`/`suspend fun` 与同目录包调用保留、`Service 接口 → ServiceImpl` 自动穿透桥接、`Mapper.xml` & `@TableName/@Table` 数据库表读写提取。
- **TypeScript / JavaScript / Vue / React / Svelte / Next.js / Nuxt / SvelteKit / NestJS / Express / Fastify / Hono**：嵌套对象路由、`createBrowserRouter` / `useRoutes`、React Router JSX `<Route>` 与 Next.js/Nuxt/SvelteKit 文件式页面路由；Next.js App & Pages API 路由；Express/Fastify/Hono（含 `app.use` 挂载与链式 `.route()`）；NestJS `@Controller` / `@Cron` / `@Processor` / `@Query` / `@Mutation`；BullMQ `new Worker`；`axios.create({ baseURL })`、`fetch()`、Nuxt `useFetch`/`$fetch`、`ky` 与 tRPC 客户端调用；Prisma `schema.prisma` / Drizzle / Mongoose / TypeORM / 反引号 SQL 模板表读写；`index.tsx/jsx/mjs` 重导出桶与 gRPC/GraphQL/WS/Payment/ES/ClickHouse/Mongo 外部服务提示。
- **Go**：Gin / Echo / Fiber / Chi / `net/http`（含 `r.Group()` / `r.Route()` / `http.HandleFunc`）、同包目录调用保留、GORM `TableName()` 表名映射与 `robfig/cron` / `asynq` 异步任务识别。
- **Rust / Ruby / PHP / C# & GraphQL / SQL DDL**：Rust Axum/Actix-web/Rocket + Diesel `table!`/SeaORM；Ruby on Rails `config/routes.rb` + ActiveRecord；PHP Laravel/Symfony `#[Route]` + Eloquent；C# ASP.NET Core / Minimal API + EF Core `DbSet<T>`/`[Table]`/`ToTable`；GraphQL SDL (`.graphql`/`.gql`) 与 `.sql` DDL 表定义提取。
- **Import 作用域门控剪枝、耦合度与架构健康度体检**：拦截无导入路径支撑的跨文件同名函数误连（如 `run()`、`load()`、`startPolling()`），支持自定义 `noise_symbols` / `proxy_prefixes` / `feature_aliases` / `menu_groups`，检测跨层循环依赖（`circular_layer`）、深调用链（`deep_call_chain`）与超大模块（`god_feature`），输出 0–100 `health_score` 评分与未匹配前后端接口审计清单。

## 常见排障

| 现象 | 处理 |
|---|---|
| 不确定本机缺什么工具或资产 | 运行 `python "<skill-dir>/scripts/codemap.py" doctor ["<仓库路径>"] [--config <配置>]` 一键检查 Python / `tomllib` / UTF-8 / `uvx` / `git` / Node / Chrome、打包模板文件及目标仓库图谱/配置/快照/三栏图状态 |
| `uvx not found` | Windows 执行 `winget install astral-sh.uv`，macOS/Linux 执行 `curl -LsSf https://astral.sh/uv/install.sh | sh` 后重开终端 |
| 超大仓库 AST 扫描或三栏图超时 | 设置 `CODEMAP_AST_TIMEOUT=<秒数>`（或 `.codemap.json` 中的 `ast_timeout`，默认 `300`，设为 `0` 关闭超时）；三栏图可通过 `CODEMAP_XFG_TIMEOUT=<秒数>`（默认 `120`）调整 |
| 某业务目录被默认排除 | 加 `--no-default-excludes`、调整 `--exclude`，或在 `.codemap.json` 中持久化配置 |
| 前后端没有自动配对 | 显式传入 `--frontend "<前端路径>" --backend "<后端路径>"`，或在 `.codemap.json` 中固定配置 |
| 修改了规则或代码删减后想完全重建 | 加 `--force` 全量重建 AST 缓存，或用 `clean --graphs` 清理缓存（保留 `narrative/`）；对比前后两次快照可用 `diff` |
| 浏览器点代码链接没唤起编辑器 | 切换网页看板右上角的编辑器下拉菜单（含 `PyCharm` / `WebStorm` / `IDEA` / `GoLand` / `Rider` / `RustRover` / `PhpStorm` / `RubyMine` / `Cursor` / `VS Code` / `Antigravity`，也可在 `.codemap.json` 中配置 `default_ide`）；执行 `codemap register-ide --list` 查看协议状态，Windows 运行 `codemap register-ide [--schemes ...]` 注册（`--uninstall` 卸载），Linux 运行 `python "<skill-dir>/scripts/open_jetbrains.py" --print-desktop <scheme>` 生成 `.desktop` |
| `node` 缺失，三栏图建不出来 | 安装 Node.js 后再跑 `map`。只跑 `analyze` / `render` 不需要 Node |
| 三栏图打开是空白 | HTML 必须和同级 `vendor/mermaid.min.js` 一起拷贝。引擎不走 CDN |
| S2 报没有 diff | `--baseline` 和当前 ref 之间要有提交。基线写进副标题的 git 信息来自最近一次 `analyze` |

## 三栏代码地图

附加命令，不改 `templates/viewer_template.html`，也不改 `codemap.html` 的搜索和点击跳转。

```bash
python "<skill-dir>/scripts/codemap.py" map "<仓库路径>" [--scenario s1|s2|s3|s4|s5] [--feature <键>] [--baseline <git-ref>] [--current HEAD] [--data <map.json>] [--slug <slug>] [--force] [--json]
python "<skill-dir>/scripts/codemap.py" render "<仓库路径>" --map
```

`render --map` 会覆盖默认的 S5 图（和 `render` 覆盖 `codemap.html` 一样）。单独的 `map` 在 HTML 已存在时要加 `--force`。

输出：`<仓库>/.codemap/xfg/<slug>/<slug>.json` 与 `<slug>.html`，以及同级 `vendor/mermaid.min.js`。

引擎、五色、树 / 说明卡 / 导览字段以 `vendor/xfg-coding-map/references/data-spec.md` 和 `references/scenarios.md` 为准。本仓库只做下面这些适配，都写在 `scripts/xfg_map.py`：

1. **默认自动生成**。读 `codemap.json`、`narrative/*.json`，页面节点再从 `graph.json` 里「谁调用了前端 API 模块」补一跳（统一功能的文件列表常常只有 API 模块）。
2. **S2/S4** 用 Python 采集和上游 `extract-diff.sh` 相同的两段 diff（`name-status`、`numstat`、提交说明、目录计数），这样 Windows 上不必装 bash。脚本原件仍在 `vendor/xfg-coding-map/scripts/extract-diff.sh`。
3. **S3** 没有单独的需求文档输入。自动路径是把当前调用链排成建议实现顺序，并在副标题标明目标态草稿。真要画一份还没写进代码的设计，用 `--data` 交手工 JSON。
4. **S4** 不自动写「建议合并」。末站是评审清单。
5. 时序图里外部参与者不会变蓝：引擎只把带 🆕 的参与者涂绿，其余涂灰。蓝色 `extc` 画在全景图和流程图上。
6. 说明卡徽标只能是上游允许的「新增 / 调整 / 测试 / 复用」。分层含义写在卡片标题里，不新造徽标值。

手写 JSON 的形状见 `vendor/xfg-coding-map/assets/example-map.json`（那是上游 xfg-2-1 样例，不是本仓库的请假演示）。
