# Toy Full-Stack Example (`leave-demo`)

> **Synthetic Toy Example**：本目录完全为开源演示与自动化冒烟测试而**全新编写的虚构玩具项目**（迷你请假审批系统），不包含任何真实业务或公司代码。

## 目录结构

- `leave-demo-api/`：虚构的 FastAPI 风格后端（含路由前缀拼接、`Depends` 注入、业务状态校验、SQL 表读写注释/语句与外部通知调用示例）。
- `leave-demo-web/`：虚构的 Vue 3 + TypeScript 风格前端（含嵌套路由表、API 封装、页面组件调用）。
- `sample-narratives/`：与静态扫描 `feature_key` 对应的通俗中文精讲 JSON 范例（`_overview.json` 与 `leave.json`），可直接用于测试 `render` 编译 `MODULES.md`、`flows/*.md` 与 `codemap.html`。

## 快速演练（从仓库根目录执行）

```bash
# 0. 查看 CLI 版本、本机/目标仓库体检与项目配置预览
python3 scripts/codemap.py --version
python3 scripts/codemap.py doctor examples/toy-fullstack/leave-demo-api
python3 scripts/codemap.py init examples/toy-fullstack/leave-demo-api --show

# 1. 自动配对前后端仓库，建图并提取全栈调用链
python3 scripts/codemap.py analyze examples/toy-fullstack/leave-demo-api

# 2. 查看模块、库表、接口、未匹配路由、架构健康度与快照对比
python3 scripts/codemap.py list examples/toy-fullstack/leave-demo-api
python3 scripts/codemap.py tables examples/toy-fullstack/leave-demo-api
python3 scripts/codemap.py endpoints examples/toy-fullstack/leave-demo-api
python3 scripts/codemap.py search leave_requests --repo examples/toy-fullstack/leave-demo-api
python3 scripts/codemap.py stats examples/toy-fullstack/leave-demo-api
python3 scripts/codemap.py diff examples/toy-fullstack/leave-demo-api

# 3. 导出 OpenAPI / Mermaid / SARIF 与 AI 子 Agent 精讲提示词包
python3 scripts/codemap.py export examples/toy-fullstack/leave-demo-api --format openapi
python3 scripts/codemap.py export examples/toy-fullstack/leave-demo-api --format mermaid --scope layers
python3 scripts/codemap.py prompt examples/toy-fullstack/leave-demo-api --missing-only --json

# 4. 追踪调用链与影响面分析
python3 scripts/codemap.py trace leave --repo examples/toy-fullstack/leave-demo-api --tables-only
python3 scripts/codemap.py impact approve_leave --repo examples/toy-fullstack/leave-demo-api --depth 4

# 5. 生成草稿骨架，或直接复制范例精讲 JSON 并执行严格体检
python3 scripts/codemap.py scaffold examples/toy-fullstack/leave-demo-api
cp examples/toy-fullstack/sample-narratives/*.json examples/toy-fullstack/leave-demo-api/.codemap/narrative/
python3 scripts/codemap.py check examples/toy-fullstack/leave-demo-api --strict

# 6. 编译 MODULES.md、flows/*.md、CODEMAP_BUNDLE.md、codemap.html，检查本地预览并生成三栏图
python3 scripts/codemap.py render examples/toy-fullstack/leave-demo-api --bundle
python3 scripts/codemap.py serve examples/toy-fullstack/leave-demo-api --check
python3 scripts/codemap.py map examples/toy-fullstack/leave-demo-api --scenario s5 --force --json

# 7. 预览并清理可再生构建产物（始终保留 narrative/*.json）
python3 scripts/codemap.py clean examples/toy-fullstack/leave-demo-api --dry-run
```
