---
name: project-goals
description: >-
  在汇报 codemap-skill 任务完成前使用：对照总指标与各子模块支撑指标，运行对应验证命令，
  并贴出改动前后的真实输出。汇报完成前必须运行对应验证命令并贴出改动前后的真实输出，禁止靠推测宣称完成。
---

# 项目目标与验证（codemap-skill）

**硬规则：汇报完成前必须运行对应验证命令并贴出改动前后的真实输出，禁止靠推测宣称完成。**

基线采集环境：本仓库 `main` @ `f9b9634`（v1.3.0），Python 3.12.3，Node 可用，已安装 `uvx`。采集日期 2026-12-30。下列「当前基线」均为当场跑出来的输出，不是文档转述。

## 总指标

**名称：** 玩具全栈示例上的确定性端到端正确性 + 仓库质量门禁全绿。

含义：对 `examples/toy-fullstack`（虚构请假审批：Vue 页 → FastAPI → Service → `leave_requests`）跑通 analyze / render / trace / impact，且 Git 零污染；同时单元测试、三栏图、ruff、mypy 全部通过。这是本技能「建图可信、查询可用、交付可打开」的最小可重复证明。

| 项 | 内容 |
|---|---|
| 当前基线 | `python3 tests/run_all.py --verbose` → 完整性 PASS；**74** 个单元测试 OK；`smoke_test.py`: `SMOKE_TEST_PASS: analyze, render, trace, impact, status, --skip-graphify, and git-exclude all passed.`；`xfg_map_test.py`: `XFG_MAP_TEST_PASS: s1 s2 s3 s4 s5 and hand JSON validated; viewer still present.`；最终 `ALL CHECKS PASSED`。`python3 tests/smoke_test.py` 单独再跑，同样 `SMOKE_TEST_PASS`。 |
| 目标值 | 保持全绿。smoke 继续锁住：`mode=fullstack`、`matched_route_count == 3`、trace 含 `leave_requests` 与 `POST /api/v1/leaves/{leave_id}/approve`、impact 含 `Impacted Features: leave`、analyze 后目标仓 `git status --short` 为空。任何回归先修到全绿，再谈新功能。 |
| 验证命令 | `python3 tests/run_all.py --verbose`（需 `uvx` + `node`）。无 uvx 时最低限度：`python3 tests/run_all.py --fast --verbose`，并在汇报里写明 E2E 未跑。 |

`tests/smoke_test.py` 源码断言（基线行为，不是目标口号）：

- analyze 输出含 `mode=fullstack`、`matched_routes=3`、`tables=1`
- 后端副本 `git status --short` 为空，`.git/info/exclude` 含 `.codemap/`
- render 后 `narratives=1/1`，HTML 含「请假申请与审批」
- `codemap.json`：`mode == "fullstack"` 且 `matched_route_count == 3`

## 子模块支撑指标

每项只保留 1 个指标。改哪一块，就跑哪一块的命令；汇报总完成时仍要跑总指标命令。

### 1. 提取器 `scripts/extractors.py`（2725 行）

| 项 | 内容 |
|---|---|
| 指标 | Python 真 AST 路由/挂载正确，且多语言 regex 提取不回归。 |
| 当前基线 | 全量 74 测通过。其中 `tests/test_residual_gaps.py` 锁住嵌套 `include_router`、`AnnAssign` 路由、MyBatis `--exclude`；`tests/round4_100_test.py` 锁住 Rust/Ruby/PHP/C#/GraphQL/Jobs/Prisma。 |
| 目标值 | 上述测试保持通过。新增框架时必须补正例、边界、负例；畸形 Python 文件不得抛未处理 `SyntaxError`（`_extract_python_ast_routes` 已在 `SyntaxError` 时返回空）。 |
| 验证命令 | `python3 -m unittest tests.test_residual_gaps tests.round3_100_test tests.round4_100_test tests.round2_enhancements_test` |

### 2. 调用图 / 影响面 `scripts/callgraph.py`（2056 行）

| 项 | 内容 |
|---|---|
| 指标 | 幽灵边剪枝与 `query_impact` 规则一致；玩具全栈配对稳定。 |
| 当前基线 | `tests/test_residual_gaps.py`：`test_impact_prunes_cross_dir_extracted_and_dot_get`、`test_impact_includes_depends_and_implements_bridge`、`test_same_stem_beats_unrelated_web_and_order_is_sorted` 通过。smoke：`matched_routes=3`。`tests/round3_100_test.py`：`test_kotlin_go_same_dir_pruning_index_tsx_barrel_and_circular_layer` 通过。 |
| 目标值 | impact 不得比 analyze 多出已被剪掉的跨目录同名边；同 stem 的 `*-web`/`*-api` 配对不被无关兄弟目录抢走。 |
| 验证命令 | `python3 -m unittest tests.test_residual_gaps.QueryImpactAlignmentTests tests.test_residual_gaps.SiblingPairingTests tests.improvements_test.CliTraceAndImpactTests`；有 uvx 时再跑 `python3 tests/smoke_test.py`。 |

### 3. 主看板 `templates/viewer_template.html`（4034 行）

| 项 | 内容 |
|---|---|
| 指标 | 单文件离线可打开：无外部 CDN，JS 语法通过，关键锚点仍在。 |
| 当前基线 | `tests/run_all.py` 完整性检查 PASS（含 `__PAGE_TITLE__` / `__CODEMAP_JSON__`、Round 4 锚点 `cmdPalette` / `healthScoreGauge` / `densityBtn` / `exportOverviewMdBtn` / `layerDepsCard`、零 `http(s)` script/link、`node --check`）。当场扫描：`external False`，slots 均为 True。`tests/test_residual_gaps.py` 的 viewer 跳转/URI 编码/`localStorage` `SecurityError` 通过。 |
| 目标值 | 继续零 CDN；不删折行全景/横向泳道；`file://` 下存储失败不白屏。 |
| 验证命令 | `python3 tests/run_all.py --fast`；`python3 -m unittest tests.test_residual_gaps.ViewerJumpAndStorageTests tests.round4_100_test.Round4ValidatorScaffoldRenderViewerXfgIdeTest.test_viewer_template_round4_anchors_and_offline_guarantee` |

### 4. 三栏图 `scripts/xfg_map.py` + `vendor/xfg-coding-map/`

| 项 | 内容 |
|---|---|
| 指标 | S1–S5 与手写 JSON 能生成，且上游校验 0 错误；主 viewer 仍在。 |
| 当前基线 | `python3 tests/xfg_map_test.py` → `XFG_MAP_TEST_PASS: s1 s2 s3 s4 s5 and hand JSON validated; viewer still present.` |
| 目标值 | 保持该 PASS 行。静态校验必须 0 错误。未跑 `render-map.mjs` 时，不得宣称 PNG/SVG 已生成（`SKILL.md` 流程五）。 |
| 验证命令 | `python3 tests/xfg_map_test.py`（需 `uvx` + `node`）。缺工具则标未跑，不许用单元测试代替 E2E 结论。 |

### 5. 精讲校验 `scripts/validator.py`

| 项 | 内容 |
|---|---|
| 指标 | 玩具样例精讲通过 strict；幻觉行号与术语泄漏能被抓住。 |
| 当前基线 | `tests/improvements_test.py`：`test_toy_sample_narratives_pass_strict_validation`、`test_validator_catches_hallucinations_corrupt_json_orphans_and_prose_leaks` 通过。`tests/round4_100_test.py`：`test_validator_round4_checks_and_quality_score` 通过。 |
| 目标值 | 样例 `examples/toy-fullstack/sample-narratives/*.json` 保持 strict 通过。放宽校验必须先证明误报，并补回归。 |
| 验证命令 | `python3 -m unittest tests.improvements_test.NarrativeValidatorTests tests.round3_100_test.TestRound3ValidatorAndRender tests.round4_100_test.Round4ValidatorScaffoldRenderViewerXfgIdeTest.test_validator_round4_checks_and_quality_score` |

### 6. 安全边界

| 项 | 内容 |
|---|---|
| 指标 | 历史恶意输入继续被拒绝。 |
| 当前基线 | `tests/security_boundaries_test.py` 全部通过（slug 穿越、XSS、validate-map 不执行、git ref、JetBrains URI）。含在 74 测之内。 |
| 目标值 | 不减少用例、不把拒绝改成放行。新出口（新 CLI 写文件/开进程）必须补同类负例。 |
| 验证命令 | `python3 -m unittest tests.security_boundaries_test` |

### 7. 静态检查（CI `static-checks`）

| 项 | 内容 |
|---|---|
| 指标 | 与 CI 相同的 ruff / mypy 命令零问题。 |
| 当前基线 | `uvx ruff check --select F,E,B,W --ignore E501 scripts/ tests/` → `All checks passed!`；`uvx mypy --ignore-missing-imports scripts/` → `Success: no issues found in 11 source files`。 |
| 目标值 | 两行成功输出保持不变。 |
| 验证命令 | 与 CI 一致：`uvx ruff check --select F,E,B,W --ignore E501 scripts/ tests/` 与 `uvx mypy --ignore-missing-imports scripts/`。本机无 uvx 时可用已安装的 `ruff` / `mypy`，但必须贴真实输出。 |

### 8. 运行环境诊断 `scripts/doctor.py`

| 项 | 内容 |
|---|---|
| 指标 | `doctor --json` 报告本机关键工具就绪。 |
| 当前基线 | `python3 scripts/codemap.py --version` → `codemap.py 1.3.0`。`python3 scripts/codemap.py doctor --json` → `ok= True`；python / tomllib / encoding / uvx / git / node / chrome / assets 均 ready。 |
| 目标值 | 技能仓自检保持 `ok= True`。缺 uvx 时允许 analyze E2E 失败，但必须在汇报里写明，不得假装 smoke 已跑。 |
| 验证命令 | `python3 scripts/codemap.py doctor --json` |

### 9. 标准库约束（文档有、CI 尚未单列）

| 项 | 内容 |
|---|---|
| 指标 | `scripts/*.py` 与 `tests/*.py` 无第三方 import。 |
| 当前基线 | 当场 AST 扫描：`nonstdlib none`。CI **没有**单独的 import 扫描 job；目前靠约定 + 代码审查。 |
| 目标值 | 继续为零。在补上自动脚本之前，改 `scripts/` 或 `tests/` 时用下面的命令自检。 |
| 验证命令 | `待补脚本`。临时命令：对 `scripts/`、`tests/` 做 stdlib import 扫描（不得把扫描脚本本身变成新的运行时依赖）。 |

## 不可踩的红线

1. **禁止**在未跑对应验证命令、未贴改动前后真实输出时宣称完成。
2. **禁止**直接 push `main`、自动合并 PR、触发部署、打 git tag。本仓当前无 tag；发版不是技能改动的默认收尾。
3. **禁止**让 `scripts/` / `tests/` 依赖 `pip install`；禁止把 `graphifyy` 从 `0.9.102` 改成浮动版本，除非走完整选型实测。
4. **禁止**修改被分析项目已跟踪的 `.gitignore`；零污染只通过 `.git/info/exclude`。
5. **禁止**放宽路径穿越、XSS、git ref、IDE URI、`validate-map.js` 不执行 HTML 这些边界。
6. **禁止**用三栏图替换 `codemap.html`，或给主 viewer 引入 CDN。
7. **禁止**让 `query_impact` 使用与 analyze 不一致的幽灵边规则。
8. **禁止**把未读源码的猜测写进 narrative 并宣称模块已精讲完成。
9. **禁止**改 vendored 引擎来「顺便」做产品功能；安全补丁必须记在 `vendor/xfg-coding-map/ATTRIBUTION.md`。
10. 本仓质量门禁以 `python3 tests/run_all.py`、CI 的 ruff/mypy 为准；文档里的手工清单不能替代这些命令。

## 汇报格式

完成时至少给出：

1. 改了哪些路径。
2. 总指标命令的**改前输出**与**改后输出**（原文粘贴关键行：测试计数、`SMOKE_TEST_PASS` / `XFG_MAP_TEST_PASS` / `ALL CHECKS PASSED`）。
3. 触及的子模块指标命令及真实输出。
4. 若某命令因缺 `uvx`/`node`/Chrome 未跑：写明未跑，不得写成通过。
