# agypo

面向 **Antigravity（AGY）** 的原生纯技能工程插件——完整迁移并去 Cursor 化的 **`pstack`** 独立技能体系（含 `24` 条 `principle-*` 与 `22` 个渐进加载 `playbooks/`）。

## 由来

`agypo` 源自 Lauren Tan（[@poteto](https://github.com/poteto)）开源在 Cursor 官方插件仓 [`cursor/plugins`](https://github.com/cursor/plugins/tree/main/plugins/pstack) 中的 **`pstack`**（MIT License），名称取自 **AGY**（Antigravity）+ **po**（`poteto` / `poteto-mode`）。

`pstack` 最初用于解决 AI 编程中常见的「堆量、未验证、过度抽象」问题，通过模块化的工程原则、任务手册与强制验证，约束 Agent 从排查、设计、编码到交付的完整过程。由于原版深度耦合了 Cursor 生态与内部工具链，本项目在保留其核心方法论与技能拆分的基础上，重构为适配 Antigravity 原生原语、零常驻侵入的纯技能插件。

## 核心特点

- **纯 skills、零常驻侵入**：不附带 `rules/AGENTS.md`、`hooks` 硬闸或外部配置文件，安装后不改变默认对话行为、不干扰全局 `GEMINI.md` 或项目自带的 `AGENTS.md`，只在调用技能时按需生效。
- **独立可组合 + 渐进加载**：全部 `57` 个技能各自保持独立 `skills/<name>/SKILL.md`，可单独调用，也可由 `agypo-mode` 按任务类型渐进加载 `playbooks/` 与 `principle-*`。
- **彻底去 Cursor 化**：零 Cursor / Bugbot / Origin / Graphite / Grok Automations / `cursor-team-kit` 依赖；全部映射为 Antigravity 原生原语（`invoke_subagent` + `Workspace="share"|"branch"`、`run_workflow`、`swarm`、`update_steps`、`ask_question`、可路由的 `ui` 槽位（默认内置 `browser`）、`/goal` + `schedule`、AGY transcript 路径与 `gh` CLI）。

## 安装即用

- **个人全局安装（推荐，跨项目通用、不污染业务仓库）**：

```bash
git clone https://github.com/Evilcome/agypo.git ~/.gemini/config/plugins/agypo
```

- **项目级安装（团队单仓共享）**：放到 `<repo>/.agents/plugins/agypo`（或通过 `.agents/plugins.json` 声明加载）。

装好后在 Antigravity 的 **Customizations** 页面一键开关（实时生效）；卸载只需删除对应目录。

## 自定义模型路由

`agypo-mode` 内置 `explore`、`mechanical`、`implement`、`hard-reason`、`adversarial`、`ui` 共 6 个默认工作槽位，开箱即用。如需按工作类型调整模型倾向或绑定自定义执行器，无需改动插件仓库，直接新建本地路由表即可：

- **覆盖优先级**：当前对话临时指令 > 项目级 `.agents/agypo-models.md` > 用户级 `~/.gemini/config/agypo-models.md` > 内置默认表；同一表中，具体技能或任务名（如 `architect`、`interrogate`）优先于所属槽位。
- **执行器语法与降级链**：支持 `subagent:<tier>`（含 `subagent:browser:<tier>`）、`swarm:<model>`、`cli:<command>` 与 `self` 四类语法，可用 `>` 串联有序降级链（如 `A > B > C`）。首选不可用、配额受限或未达 `notes` 触发门槛时按顺序降级；走覆盖路由或发生降级时在汇报中注明实际命中的执行器。
- **派活护栏**：可在同文件中附加 `## Dispatch guardrails` 声明不派活边界、盲评隔离、审查门禁或 UI 服务起停分工。

通用配置示例（`~/.gemini/config/agypo-models.md`）：

```markdown
# Local agypo model routing

| slot / skill | route | notes |
|---|---|---|
| explore | subagent:flash > subagent:inherit | 只读调研优先轻量档位 |
| mechanical | subagent:flash > subagent:flash_lite | 历史切片与批量检索 |
| implement | subagent:inherit | 常规功能实现与重构 |
| hard-reason | subagent:pro | 复杂根因排查与深度分析 |
| design-review | swarm:claude-opus > self | 零上下文独立盲评，禁 `fork`（避免与内置 `architect` 技能重名） |
| interrogate | cli:my-review-cli > subagent:pro > self | 推送前只读 diff 审查（保留 `adversarial` 槽给 `arena`/`eval`） |
| ui | cli:my-browser-check > subagent:browser:flash > self | 主控负责起停服务并传目标 URL |

## Dispatch guardrails

- 小改动、常规修 Bug 及最终验收与提交由主控直接完成，不外派。
- 盲评与对抗审查禁止传 `fork`，也不得先喂主控草稿。
```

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
