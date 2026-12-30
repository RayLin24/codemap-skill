---
name: empirical-research
description: >-
  在把新需求、新技术选型或新想法写进 codemap-skill 正式代码之前使用：必须依次通过原则关
  （design-principles）、目标关（project-goals）、最小实测关（独立脚本/样本对比/实测数据）。
  输出固定四段：结论四选一、实测证据、原则与目标核对、最小落地步骤。
---

# 实证调研（codemap-skill）

新需求、新技术选型、新想法，在改 `scripts/`、`templates/`、`vendor/`、`tests/` 或 CLI 行为之前，必须依次过三关。跳关、用文档想象代替实测、或先改正式代码再补证据，一律停下来重做。

对照文件：

- 原则关：`.cursor/skills/design-principles/SKILL.md`
- 目标关：`.cursor/skills/project-goals/SKILL.md`

## 三关顺序（不可对调）

### 第一关：原则关

把想法写成一个二选一（或「做 / 不做」），逐条对照 P1–P8。

必须回答：

- 它会不会放宽安全边界？（P1）
- 它会不会增加无 Import 依据的同名调用边？（P2）
- 它会不会让 `impact` 与 `analyze` 规则分叉？（P3）
- Python 路径是否在放弃 `ast.parse`？（P4）
- 是否要给 `scripts/` 或 `tests/` 加 pip 依赖，或解开 `graphifyy[sql]==0.9.102` 钉扎？（P5）
- 是否替换 `codemap.html`、给主 viewer 加 CDN、或改 xfg 引擎而不是适配器？（P6）
- 是否改目标仓 `.gitignore`？（P7）
- 是否允许未读源码的精讲？（P8）

原则冲突时按 design-principles 的优先级裁决。原则关失败 → 结论只能是 **放弃** 或 **需人工拍板**，不得进入改正式代码。

### 第二关：目标关

指出该想法冲击 project-goals 的哪一条指标：

- 总指标：`python3 tests/run_all.py` 全绿，smoke 锁 `matched_routes=3` 与 Git 零污染。
- 子模块：提取器 / 调用图 / 主看板 / 三栏图 / 校验器 / 安全 / ruff+mypy / doctor / 标准库扫描。

若想法会让某条基线从绿变红，必须先给出「如何仍保持目标值」的证据计划。说不清对哪条指标负责 → **需人工拍板**。

### 第三关：最小实测关

用最低成本拿到对比数据，禁止先铺开重构。按问题类型选一种（可组合，但仍要小）：

| 问题类型 | 最小实测 | 不要做的事 |
|---|---|---|
| 提取精度（路由/表/任务） | 在临时目录写 10–30 行夹具，调用现有 `extract_repo_metadata` 或 `_extract_python_ast_routes`，打印抽出的 method/path | 先改 2700 行的 `extractors.py` 再看玩具仓 |
| 幽灵边 / impact | 造两个无 import 的同名 `run()` 文件，对比 `is_ghost_cross_file_call` 与 `query_impact` 结果 | 用「真实大仓感觉边更多了」当证据 |
| 全栈配对 / URL | 复制 `examples/toy-fullstack` 到临时目录，跑 `analyze`，核对 `matched_route_count` 与 path | 只读 `leave.py` 就断言前缀正确 |
| 新语言/新框架 | 先 regex/AST 原型脚本 + 正/负例输出；确认 stdlib 能做再进 `extractors.py` | 先 `pip install` 解析器 |
| 依赖/版本（如升级 graphifyy） | 临时 venv 或 `uvx --from` 对玩具仓跑 analyze，对比模块数、幽灵边、smoke 断言 | 直接改 `GRAPHIFY_SPEC` |
| viewer / 三栏图 | 改模板副本或生成 HTML，查 CDN 字符串、`node --check`、`validate-map.js` | 只打开浏览器看一眼 |
| 安全 | 把 `tests/security_boundaries_test.py` 里的恶意输入打到原型上 | 用「应该没问题」代替负例 |
| 性能/超时 | 对玩具仓或一份固定样本记耗时；超时看 `CODEMAP_AST_TIMEOUT` | 无数据就改默认 300s |

实测必须留下：命令、输入样本、关键输出、与当前基线的差异。没有这些，第三关失败。

## 固定四段输出

调研结束时，回复必须恰好按下面四段组织（可加标题，不可缺段，不可改成散文游记）。

### ① 结论（四选一）

只能选一个：

- **采用**：三关都过，证据支持按原想法做。
- **调整后采用**：方向可留，但必须改范围/做法（写明改哪一点）。
- **放弃**：原则关失败，或实测证明有害/无收益。
- **需人工拍板**：证据不足、指标冲突、或触及许可证/vendored 引擎/发版策略。

### ② 实测证据

粘贴真实命令与输出摘要（关键行即可，但必须是跑出来的）。写明：

- 样本是玩具仓、临时夹具，还是历史恶意输入；
- 改前基线数字（至少引用 project-goals 的当前基线或当场复跑结果）；
- 改后或原型数字；
- 未跑的命令及原因（缺 uvx/node/Chrome）。

### ③ 原则与目标核对

- 列出命中的原则编号，以及它如何限制了方案。
- 列出受影响的总指标/子模块指标，以及验证命令。
- 若某原则改变了决定，用一句话写明「哪条原则改变了哪个决定」。

### ④ 最小落地步骤

只列把已通过方案合入正式代码的最少步骤，例如：

1. 改哪个函数/文件；
2. 补哪条测试（优先扩现有 `tests/*_test.py`，而不是新框架）；
3. 跑哪条 project-goals 命令；
4. 文档是否只需改 `SKILL.md` / `reference.md` / `CHANGELOG.md` 中真正过时的句子。

禁止在本段夹带：无关重构、顺手升级依赖、重排目录、替换 viewer、扩大 CLI 表面。那些必须另开一次三关。

## 本仓库里特别容易误判的选型

这些是历史上真实出现过的分叉，调研时优先拿来当对照，而不是重新空谈：

1. **主 viewer 要不要换成三栏引擎？** PR #2 选择保留 `codemap.html`，三栏图做 `map` 附加交付。
2. **流程画布继续用 SVG 泳道，还是 HTML 卡片？** PR #1 选择 HTML 卡片 + 折行全景/横向泳道，且只改 `templates/viewer_template.html`。
3. **`validate-map.js` 继续 `new Function` 图省事，还是只解析数据？** PR #3 选择不执行 HTML。
4. **Python 路由继续加 regex，还是维持 AST？** 当前 `_extract_python_ast_routes` 与嵌套 `include_router` 合成（PR #6）依赖真 AST。
5. **impact 为了多召回而放宽剪枝？** PR #6 选择与 analyze 对齐，并补 `Depends` / `implements_bridge`。
6. **过期 PR #4 直接合进已前进的 v1.3.0？** 实际关闭 #4，按 v1.3.0 重做为 PR #6，避免回退 Round 4。

## 何时可以不走完整三关

仅文档错别字、注释笔误、且不改命令语义与测试断言时，可跳过第三关，但仍须跑 `python3 tests/run_all.py --fast` 并贴输出。任何行为变化、默认值变化、新依赖、新子命令、viewer/vendor 变化，都必须三关走完。
