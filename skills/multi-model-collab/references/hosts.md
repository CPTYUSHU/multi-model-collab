# 在不同的主控里使用

本技能遵循 Agent Skills 开放标准（https://agentskills.io），同一个文件夹放进不同工具的技能目录就能用。主控是谁都行；执行者是本机装好的其他命令行。主控和执行者是同一个工具也可以（比如 Claude Code 主控再派一个 Fable 后台单），但同家族的活优先用宿主自己的子代理。

## Claude Code

- **安装位置：** `~/.claude/skills/multi-model-collab/`（全局），或项目里的 `.claude/skills/multi-model-collab/`。
- **使用：** 提到"多模型协同""交叉复核""派给 agy"等，它会自动加载；也可以输入 `/multi-model-collab` 主动调用。
- **权限：** 派单要用 Bash 运行 `python3 …/collab.py`，第一次会请求权限。常用的话，可以在设置里放行这条命令。
- **长任务：** 派单可能要几分钟到几十分钟，用后台运行，等它跑完会收到通知，不用轮询。
- **同家族：** 要一个 Claude 小助手时，直接用子代理（可以指定模型），比 `collab.py run claude` 省事。要另开一个不同模型、可以续接的后台会话时，才用 `run claude`。
- **额度：** 输入 `/usage` 查看（以你的版本为准）。

## Codex

- **安装位置：** `~/.agents/skills/multi-model-collab/`（全局），或仓库里的 `.agents/skills/multi-model-collab/`。较早的版本用 `~/.codex/skills/`。
- **桌面端：** ChatGPT 桌面应用里的 Codex 和命令行共用 `~/.codex`，同样读 `~/.codex/AGENTS.md`、`config.toml` 和 `~/.agents/skills/`（作者 2026-12-12 从桌面端的会话记录核对）。规则和技能在对话开始时读一次，改完要新开对话才生效。
- **使用：** 任务匹配时会自动选用；也可以输入 `$multi-model-collab` 主动调用，或用 `/skills` 查看。
- **沙箱（最常见的卡点）：** 调 agy、claude、grok 要联网，还要读它们在家目录下的登录信息和配置，这些在 Codex 默认的沙箱里通常做不到。第一次派单时 Codex 会请求在沙箱外运行，批准即可。只在你信任的目录里才考虑放宽整个会话的沙箱。
  不想每次批准，可以在 `~/.codex/rules/default.rules` 里只放行派单这一条命令：`prefix_rule(pattern = ["python3", "<本技能目录的绝对路径>/scripts/collab.py"], decision = "allow")`。路径要和 Codex 实际写出的命令一字不差，写好后用 `codex execpolicy check -r ~/.codex/rules/default.rules python3 <同一个路径> run agy x` 核对能匹配上。放行以后这条命令整个跑在沙箱外，派出去的执行者也不受 Codex 沙箱约束。
- **同家族：** 不要用 `collab.py run codex` 派给 Codex 自己。
- **额度：** 输入 `/status` 查看（以你的版本为准）。在 Codex 里看不到别家的额度。

## Antigravity（agy 当主控）

- **安装位置：** `~/.gemini/config/skills/multi-model-collab/`（全局），或工作区里的 `.agents/skills/multi-model-collab/`。命令行版也读 `~/.gemini/antigravity-cli/skills/`。
- **使用：** 自动选用，或输入 `/multi-model-collab`。
- **注意：** agy 当主控时，长资料和多模态的活它自己做；正式前端、中文写作、架构方案按画像派给 Claude；安全审计和关键结论找另一家背靠背复核。

## 其他支持 Agent Skills 的工具

把 `skills/multi-model-collab/` 整个文件夹复制到该工具的技能目录即可。工具不支持技能的话，也可以把 `SKILL.md` 的内容贴进它的规则文件（如 `AGENTS.md`），再手动调用脚本。
