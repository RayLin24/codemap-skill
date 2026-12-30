# AGENTS.md

`codemap` 是面向 AI 编程助手与开发者的本地确定性代码图谱技能：静态建图后由 Agent 写中文业务精讲，编译 Markdown 手册与离线看板 `codemap.html`。

本文件只做入口。Cursor、Claude Code、Codex 等工具命中下列时机时，先读取对应 Skill 全文再动手。

## 核心验收

汇报完成前必须运行对应验证命令，并贴出改动前后的真实输出：

```bash
python3 tests/run_all.py --verbose
```

无 `uvx` 时最低限度：`python3 tests/run_all.py --fast --verbose`，并写明 E2E 未跑。

静态检查：`uvx ruff check --select F,E,B,W --ignore E501 scripts/ tests/` 与 `uvx mypy --ignore-missing-imports scripts/`。

## 核心 Skill

| 触发时机 | 路径 |
|---|---|
| 方案二选一：AST/正则提取、幽灵边与 impact、三栏图与离线 viewer、stdlib 零依赖、Git 零污染、安全边界 | `.cursor/skills/design-principles/SKILL.md` |
| 汇报任务完成前：对照总指标与子模块指标，运行验证命令，贴改动前后真实输出 | `.cursor/skills/project-goals/SKILL.md` |
| 新需求、新技术选型或新想法写入正式代码前：原则关 → 目标关 → 最小实测关 | `.cursor/skills/empirical-research/SKILL.md` |
