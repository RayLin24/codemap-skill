# Toy Full-Stack Example (`leave-demo`)

> **Synthetic Toy Example**：本目录完全为开源演示与自动化冒烟测试而**全新编写的虚构玩具项目**（迷你请假审批系统），不包含任何真实业务或公司代码。

目录结构：
- `leave-demo-api/`：虚构的 FastAPI 风格后端（含路由前缀拼接、`Depends` 注入、业务状态校验、SQL 表读写注释/语句与外部通知调用示例）。
- `leave-demo-web/`：虚构的 Vue 3 + TypeScript 风格前端（含嵌套路由表、API 封装、页面组件调用）。
- `sample-narratives/`：与静态扫描 `feature_key` 对应的通俗中文精讲 JSON 范例（`_overview.json` 与模块 JSON），可直接用于测试 `render` 编译 `MODULES.md`、`flows/*.md` 与 `codemap.html`。
