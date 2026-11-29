# agypo

面向 **Antigravity（AGY）** 的原生纯技能工程插件——完整迁移并去 Cursor 化的 **`pstack`** 独立技能体系（含 `24` 条 `principle-*` 与 `22` 个渐进加载 `playbooks/`）。

## 核心特点

- **纯 skills、零常驻侵入**：不附带 `rules/AGENTS.md`、`hooks` 硬闸或外部配置文件，安装后不改变默认对话行为、不干扰全局 `GEMINI.md` 或项目自带的 `AGENTS.md`，只在调用技能时按需生效。
- **独立可组合 + 渐进加载**：全部 `57` 个技能各自保持独立 `skills/<name>/SKILL.md`，可单独调用，也可由 `agypo-mode` 按任务类型渐进加载 `playbooks/` 与 `principle-*`。
- **彻底去 Cursor 化**：零 Cursor / Bugbot / Origin / Graphite / Grok Automations / `cursor-team-kit` 依赖；全部映射为 Antigravity 原生原语（`invoke_subagent` + `Workspace="share"|"branch"`、`run_workflow`、`swarm`、`update_steps`、`ask_question`、内置 `browser`、`/goal` + `schedule`、AGY transcript 路径与 `gh` CLI）。

## 安装即用

- **个人全局安装（推荐，跨项目通用、不污染业务仓库）**：

```bash
git clone https://github.com/Evilcome/agypo.git ~/.gemini/config/plugins/agypo
```

- **项目级安装（团队单仓共享）**：放到 `<repo>/.agents/plugins/agypo`（或通过 `.agents/plugins.json` 声明加载）。

装好后在 Antigravity 的 **Customizations** 页面一键开关（实时生效）；卸载只需删除对应目录。

## 目录结构

```text
agypo/
├── plugin.json                     # AGY 插件清单
└── skills/
    ├── agypo-mode/                # 主编排入口 + worker.md + 22 个按需 playbooks/ + worktree-audit.sh
    ├── agypo-help/                # 技能路由与提示词指南
    ├── principle-*/SKILL.md        # 24 条独立工程原则（渐进加载，亦可单独调用）
    └── <workflow>/SKILL.md         # 31 个独立工作流技能（architect, arena, interrogate, swarm, correct,
                                    # blast-radius, how, why, teach, tdd, recall, reflect, ketchup,
                                    # no-comments, unslop, benchmark-checklist, figure-it-out,
                                    # show-me-your-work, create/maintain-verification-skill, statechart 等）
```
