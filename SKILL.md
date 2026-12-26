---
name: codemap
description: >-
  全局代码图谱与业务调用链说明书（兼容旧名 module-map）：对任意单仓或前后端配对全栈项目做本地确定性
  AST 静态建图、Import 作用域幽灵边清洗、入口到数据库表的多跳调用树提取、前后端路由自动拼接，
  再由并行 Agent 读源码写出通俗直白的中文业务精讲（30 秒看懂、举例、
  带判断和循环的业务流程图、每步挂代码行号、关键规则、踩坑、术语小抄、状态流转、库表读写），
  双载体产出项目内 .codemap/MODULES.md + flows/*.md
  与离线交互式网页看板 codemap.html（自动写入 .git/info/exclude，零污染 Git）。
  Use when the user invokes /codemap, /module-map, or asks to understand codebase modules,
  call chains, business logic, code flow, impact analysis, or "代码图谱 / 模块地图 / 梳理调用链路 /
  理清业务逻辑和代码流程 / 改 X 会影响谁".
---

# codemap（代码图谱与全栈业务调用链）

本技能帮助用户（包括刚接手陌生项目的新人）在任意代码仓库中**一眼看清每个模块的业务逻辑、端到端代码调用链路、核心判断规则、状态机流转以及数据库表读写**。

- **默认输出目录**：当前项目根下的 `<repo>/.codemap/`，脚本会自动将 `.codemap/` 写入 `.git/info/exclude`，**绝不修改 `.gitignore`，绝不污染 `git status`**。
- **自动全栈联动**：若检测到同父目录或同工作区存在配对的前后端仓库（如 `*-web` + `*-api`、`frontend` + `backend`），默认自动打通 **「前端页面 → axios/fetch 请求 → 后端接口 → Service 业务规则 → Repository/Mapper → 数据库表」** 完整故事线（若只需单仓加 `--single`）。
- **单源双交付**：所有 AI 撰写的中文精讲落盘为 `.codemap/narrative/_overview.json` 与 `.codemap/narrative/<feature_key>.json`（每个模块独立文件，天然支持并行子 Agent 无冲突写入与断点续写），最后通过 `render` 命令一键同步编译出：
  1. `.codemap/MODULES.md`（全局导航手册）
  2. `.codemap/flows/<feature_key>.md`（每个业务模块的完整图文拆解）
  3. `.codemap/codemap.html`（单文件离线交互式产品说明书，支持 `Ctrl+K` 命令面板、架构健康度仪表盘、层级/模块依赖 SVG 与缩放下载、模块收藏、未匹配路由审计、紧凑密度切换、离线导出 Markdown，右上角切换 `Cursor / VS Code / IDEA / PyCharm / WebStorm / GoLand / Rider / RustRover / PhpStorm / RubyMine` 点击任意步骤直达源码行）
  4. 可选 `.codemap/CODEMAP_BUNDLE.md`（`render --bundle`）及 `export` 多格式产物（OpenAPI 3.0.3 / DOT / Mermaid / CSV / SARIF 2.1.0）

---

## 工作流路由（按用户意图选一种）

| 场景 | 触发示例 | 执行流程 |
|---|---|---|
| **① 全景摸底（默认）** | `/codemap`、「帮我梳理这个项目的代码图谱和调用链」 | 走「全景建图与全模块精讲流程」 |
| **② 单模块/单接口深潜（trace）** | 「理清请假审批模块的业务逻辑和代码流程」「追踪 `POST /api/v1/leaves` 链路」 | 走「单点深潜流程」 |
| **③ 变更影响面反查（impact）** | 「改 `leave_service.py::approve_leave` 会影响哪些接口和页面？」 | 走「影响面反查流程」 |
| **④ 代码更新后增量同步（sync）** | 「更新代码图谱」「同步一下 codemap」 | 跑 `analyze` + `diff` 查看 `stale_features` 与架构变动，**只重读并更新变动的模块 JSON**，再 `render` |
| **⑤ 三栏代码地图（附加）** | 「出一张三栏全景图」「跟着流程走讲这个模块」「这次迭代改了什么」 | 在 `analyze` / `render` 之后跑 `map`，或 `render --map`。不替换 `codemap.html` |

---

## 流程一：全景建图与全模块精讲（默认）

### 第 1 步：静态建图、幽灵边清洗与全栈调用树提取

用本技能目录下的 `scripts/codemap.py` 执行分析（未指定仓库时默认当前工作目录 `.`）：

```bash
python "<skill-dir>/scripts/codemap.py" analyze "<仓库路径>"
```

- 依赖 `uvx`（用于零安装拉起固定版本 `graphifyy[sql]==0.9.102`，纯本地离线 AST，不消耗 LLM API）；首次在陌生环境运行前可先执行 `python "<skill-dir>/scripts/codemap.py" doctor "<仓库路径>"` 检查依赖、资源与目标仓库图谱状态。
- 如项目需要固定排除目录、自定义前端代理前缀、别名合并或默认 IDE，可用 `init` 生成 `.codemap.json`（也支持 `.codemap.toml`），`analyze`/`render`/`doctor` 会自动读取或通过 `--config` 指定。
- 常用参数见 [reference.md](reference.md)：`--single`（强制单仓）、`--frontend <dir> --backend <dir>`（手动配对）、`--skip-graphify`（跳过 AST 重扫仅重聚合）、`--force`（强制全量重扫）、`--outside`（改存到仓库外 `<父目录>/.codemap/<仓库名>`）。
- 建图后可用 `list` / `tables` / `endpoints [--unmatched]` / `diff` / `search <关键词>` / `stats` 快速检索模块、符号、接口、异步任务、GraphQL、库表与健康度评分；需要清理可再生缓存（不删 `narrative/`）时可用 `clean [--dry-run]`。
- 脚本运行结束后会打印 `missing_narratives`（尚未写通俗精讲的模块）与 `stale_features`（自上次运行后源码发生改动的模块，渲染后会在 `MODULES.md` 与 `codemap.html` 中高亮「待刷新」）。
- 如需为待写模块预填真实 `file` / `line` / `symbol` / `tables` 及起始 Mermaid 骨架，可先运行 `python "<skill-dir>/scripts/codemap.py" scaffold "<仓库路径>"`（生成带 `"_draft": true` 的草稿，不会覆盖已有精讲；写完业务正文后记得删掉 `"_draft"` 字段）。

### 第 2 步：读静态事实骨架，规划并行分批精讲

阅读 `<repo>/.codemap/MODULES.skeleton.md`，核对：
- 系统分层、源码规模、架构健康度评分与识别出的所有业务功能键（`feature_key`）；
- 每个功能已自动提取好的：**前端页面入口、前后端匹配接口、异步任务、GraphQL 入口、Entry-to-Sink 多跳调用树、识别到的数据库表与外部能力、状态常量**，以及未匹配前后端路由审计清单。

> **写作铁律（防编造 + 说人话）**：
> 1. **只写读过的源码事实**：文件、行号、函数名、接口路径、表名、数字（超时、重试次数、保留天数）必须来自静态骨架或你实际读过的源码，禁止猜想。
> 2. **用通俗直白的大白话说人话**：像跟刚来的同事当面讲，不用术语，说得连贯、简单、短。
>    - 短句，一句一个意思，超过 40 字就拆开；主语用「你 / 业务人员 / 管理员 / 系统 / AI」。
>    - 说明文字里**不出现**函数名、类名、字段名、表名、接口路径、英文缩写。这些只放进 `code`、`tables`、`key_steps`、`sequence_mermaid` 字段。
>    - 不用黑话：编排、链路、闭环、兜底、赋能、落库、乐观锁、幂等、异步作业、管线、租约、降级……都换成大白话（例如「乐观锁」→「别人刚改过就先拦下，把最新内容带回来」）。
>    - 绕不开的业务词（如「审批流」「配额」）放进 `glossary`，用一句大白话解释，页面上会自动给它加悬停说明。
> 3. **按业务流程写，不按代码分层写**：`flow` 的每一步是用户能感知的一个业务动作（谁做了什么 → 系统判断了什么 → 结果是什么）。判断写成 `decision`（是/否两条路），重复做的写成 `loop`。「前端调接口」「路由转给服务」这种代码搬运不算一步，它们放进技术视角 `key_steps`。
> 4. **「为什么」只写不显然的**：`why` 一句话（≤ 30 字），讲这样设计是防什么问题；显而易见的不写。
> 5. **要素齐全**（schema 见 [reference.md](reference.md#narrative-json-schema)）：`one_liner`、`tldr`（3 条）、`example`（一个具体例子）、`flow`（每步挂 `code` 行号）、`rules`、`pitfalls`、`glossary`；外加给改代码的人看的技术视角 `key_steps` + `sequence_mermaid`，以及 `state_machine`（如有）、`tables`。
> 6. **写完按通俗标准自查一遍**：逐条读每个说明字段，删掉术语、套话和重复；问自己「不懂代码的业务同事能读懂吗」，读不懂就重写。

### 第 3 步：并行派发子 Agent，为每个模块写 `narrative/<key>.json`

- **小项目（待写模块 ≤ 5 个）**：主 Agent 逐个精读关键源码并写入 `.codemap/narrative/<key>.json` 和 `_overview.json`。
- **中大项目（待写模块 > 5 个）**：**必须使用子 Agent 并行分批处理**（每批 3～5 个模块，互不冲突，因为每个模块各自写独立的 `.codemap/narrative/<key>.json` 文件！）。可直接运行 `python "<skill-dir>/scripts/codemap.py" prompt "<仓库路径>" --missing-only --batch-size 4 --json` 自动生成带源码路径、调用链锚点与写作规范的分批子 Agent 任务包。
- 给每个子 Agent 清晰下发：
  - `codemap.json` 或 `trace <key>` 输出的调用树路径；
  - 前后端仓库根目录绝对路径；
  - 它负责的 3～5 个 `feature_key`；
  - 精确 JSON Schema（见 [reference.md](reference.md#narrative-json-schema)）与要求：**必须实际读入口文件、核心 Service/Domain 函数及 Repository/Mapper 源码，产出通俗中文精讲并直接落盘为 `.codemap/narrative/<key>.json`**；
  - 上面第 2 步的写作铁律原文（尤其是「说人话」和「按业务流程写」两条），并要求它落盘前按通俗标准自查改一遍；
  - 可参考的范例：已按新写法写好的模块 JSON（如本技能仓库内的 `examples/` 范例或项目里已有的 `narrative/<sample>.json`）。
- 同时由主 Agent（或单独子 Agent）汇总全局架构，写入 `.codemap/narrative/_overview.json`（含 3 分钟项目总览、技术栈标签、每个架构层的通俗职责、3～5 条架构体检发现）。

### 第 4 步：编译全套交付物并自检

全部 `narrative/*.json` 落盘后，运行渲染器一键同步生成 Markdown 与交互式网页看板（加 `--bundle` 可额外生成单文件 `CODEMAP_BUNDLE.md`）：

```bash
python "<skill-dir>/scripts/codemap.py" render "<仓库路径>"
```

自查 4 项：
1. 运行 `python "<skill-dir>/scripts/codemap.py" check "<仓库路径>" --strict`（等价于组合 `status` + `validate --strict`），确认 0 错误、0 警告、高 `quality_score`、`MISSING (0)`、无残留 `DRAFT_NARRATIVES` 且 `OVERVIEW: yes`（确保没有损坏 JSON、孤儿精讲、越界行号或符号错位）；
2. 确认 `.codemap/codemap.html`、`.codemap/MODULES.md` 及 `.codemap/flows/*.md` 均已生成；
3. 检查仓库 `git status --short` 与运行前完全一致（验证 `.git/info/exclude` 生效、零污染 Git）；
4. 向用户简洁汇报：
   - 交互看板 `.codemap/codemap.html` 与总览文档 `.codemap/MODULES.md` 的可点击链接；
   - 架构健康度评分、覆盖模块数、打通的前后端全栈链路数、识别的核心表与清洗的幽灵误连边；
   - 3～5 条最值得关注的架构与代码体检发现。

---

## 流程二：单模块 / 单接口业务链路深潜（`trace`）

当用户问「帮我理清 `<某模块/某接口/某页面>` 的业务逻辑和代码流程」时：

1. 若 `.codemap/codemap.json` 不存在，先执行一次 `analyze`（通常十几秒到 1 分钟）；
2. 运行命令导出精确多跳调用树与库表清单：
   ```bash
   python "<skill-dir>/scripts/codemap.py" trace "<模块键或URL片段>" --repo "<仓库路径>"
   ```
3. 顺着调用树**逐跳精读真实源码**（前端触发点 → 接口层 → Service 编排 → 领域算法/分支条件 → Repository/SQL 表读写/外部服务调用）；
4. 在回复中用新手能秒懂的方式讲清 **业务故事 → 端到端 Mermaid 时序图 → 逐步代码行号对照 → 核心判断规则与异常分支 → 读写库表与状态变化**；
5. 同时将补充完善后的结果更新进 `.codemap/narrative/<key>.json` 并跑一次 `render`，让网页看板和 `flows/<key>.md` 永久沉淀下来。

---

## 流程三：变更影响面反查（`impact`）

当用户问「改 `<函数 / 类 / 文件 / 表>` 会影响哪些模块、接口和前端页面」时：

1. 运行反向爆炸半径命令：
   ```bash
   python "<skill-dir>/scripts/codemap.py" impact "<符号名或 文件::符号>" --repo "<仓库路径>" --depth 4
   ```
2. 结合返回的直接调用方、上游后端接口与跨仓匹配到的前端调用点，抽读关键调用处源码核实（尤其警惕动态调用、反射、事件总线、同名字符串拼接）；
3. 按「受影响前端页面 → 受影响后端接口 → 直接依赖代码位置（含 `file:line`）→ 回归验证建议」结构清晰汇报。

---

## 流程四：增量更新（`sync`）

当项目已有 `.codemap/` 且代码有了新提交或本地改动时：

1. 运行 `python "<skill-dir>/scripts/codemap.py" analyze "<仓库路径>"`（依托 `graphify` 增量缓存，通常只需数秒）；
2. 查看输出的 `stale_features` 与 `missing_narratives`；
3. **只重读并更新变动的模块 JSON**（未改动模块的 `narrative/*.json` 原样保留，省时省 Token）；
4. 运行 `render` 同步刷新 `MODULES.md`、`flows/*.md` 和 `codemap.html`。需要三栏图时加 `--map`，或再跑一次 `map`。

---

## 流程五：三栏代码地图（附加交付，不替换现有看板）

这是在 `codemap.html` 之外多交的一张图，引擎来自 [xfg-coding-map-skills](https://github.com/fuzhengwei/xfg-coding-map-skills)（MIT，作者 xiaofuge，见 `NOTICE`）。生成只替换模板的 MAP-DATA 区，不改引擎。

默认从已经分析好的调用链和中文精讲自动填 JSON，再交给 `build-map.mjs`。手写 JSON 只是逃生口，不是唯一路径。

```bash
# 演示仓库：虚构请假审批。先 analyze，把范例精讲放进 .codemap/narrative/，再编译看板并出三栏图
python "<skill-dir>/scripts/codemap.py" analyze "<skill-dir>/examples/toy-fullstack"
cp "<skill-dir>/examples/toy-fullstack/sample-narratives/"*.json "<skill-dir>/examples/toy-fullstack/.codemap/narrative/"
python "<skill-dir>/scripts/codemap.py" render "<skill-dir>/examples/toy-fullstack" --map
```

`render --map` 默认场景是 **S5 架构导览**。其它场景：

```bash
python "<skill-dir>/scripts/codemap.py" map "<仓库路径>" --scenario s1 --feature leave
python "<skill-dir>/scripts/codemap.py" map "<仓库路径>" --scenario s3 --feature leave
python "<skill-dir>/scripts/codemap.py" map "<仓库路径>" --scenario s2 --baseline <git-ref>
python "<skill-dir>/scripts/codemap.py" map "<仓库路径>" --scenario s4 --baseline origin/main
python "<skill-dir>/scripts/codemap.py" map "<仓库路径>" --data "<手写 map.json>" --force
```

| 场景 | 自动数据从哪来 | 图上怎么说 |
|---|---|---|
| S1 教学章节 | 一个功能的调用链 + narrative | 顺着主链路讲这一章 |
| S2 迭代对比 | `git diff <baseline>..HEAD`（与上游 `extract-diff.sh` 同一套两段 diff）+ 变更文件的直接调用邻居 | 绿色是本次变更，灰色是没改但被调用到的邻居 |
| S3 需求蓝图 | 同一条已分析调用链，按依赖排成开发顺序 | 副标题写明「目标态草稿，不是独立需求文档，也不是已验证的新实现」 |
| S4 PR 讲解 | 与 S2 相同的 diff，默认基线 `origin/main` 或 `main` | 末站是评审清单，不自动给合并结论 |
| S5 架构导览 | 全栈调用链（页面来自 graph.json 里调用 API 模块的那一跳） | 一次请求从页面走到表和外部通知 |

产物在 `<仓库>/.codemap/xfg/<slug>/`：中间 JSON、`<slug>.html`、同级 `vendor/mermaid.min.js`。`.codemap/` 仍走 `.git/info/exclude`。打开 HTML 时不要把 `vendor/` 拆走。需要 Node 才能把 JSON 填进模板。校验：

```bash
node "<skill-dir>/vendor/xfg-coding-map/scripts/validate-map.js" "<slug>.html"
node "<skill-dir>/vendor/xfg-coding-map/scripts/render-map.mjs" --html "<slug>.html"
```

`validate-map.js` 只解析 MAP-DATA 里的 JSON / 数据字面量，不会执行 HTML 里的脚本。对不信任的 HTML 也只做结构检查。

静态校验必须 0 错误。有 Node 22+ 和 Chrome 时再跑渲染验收；没跑过就不能说 PNG/SVG 已经生成。字段契约以 `vendor/xfg-coding-map/references/data-spec.md` 为准。已知边界见 [reference.md](reference.md#三栏代码地图)。
