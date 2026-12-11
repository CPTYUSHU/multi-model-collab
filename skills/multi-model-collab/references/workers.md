# 各执行者的调用方式

脚本 `collab.py` 已经把下面这些写法封装好了。没有脚本、或者要用脚本没覆盖的功能时，照这里直接调命令行。

## agy（Google Antigravity 命令行，Gemini 4 系列）

**准备：** 按 Antigravity 官方文档装好命令行，在终端里运行一次 `agy` 完成登录。

**命令：**

```bash
agy -p "<任务书>" --mode plan --output-format json                  # 只读（计划模式）
agy -p "<任务书>" --mode accept-edits --output-format json          # 允许改文件
agy -p "<任务书>" --model gemini-4-carbon-high --output-format json # 指定模型
agy -p "<返工意见>" --conversation <会话号> --output-format json     # 接着之前的会话
```

- 返回的 JSON 里 `status` 是 `SUCCESS` 才算成功，答案在 `response`，会话号在 `conversation_id`。
- 项目外的文件要加 `--add-dir <目录>` 才能读写。要固定格式的结果可以加 `--json-schema <文件>`。
- **不加 `--mode` 不是只读（1.5.28 版实测）。** 默认模式下终端命令会被自动执行（实测能新建文件），只有直接改文件会被拒绝。只读任务一定要加 `--mode plan`：问题照常读材料、回答；如果任务书要它动手，它只写一份计划等批准，不会真改。
- **计划模式下它手里只有 `read_file`。** 实测 agy 没有列目录、搜索文件的工具，这些全靠终端命令，而计划模式里终端命令一律被拒。所以只读任务书要写明要读的文件绝对路径；脚本会在只读单后面自动附上项目文件清单（git 仓库用 `git ls-files`，最多 300 条）。确实需要它自己翻目录、grep 的活，只能不加 `--mode`，任务书写明只准跑只读命令，事后核对改动。这不是强制只读，敏感目录别这么派。
- 加 `--sandbox` 不等于只读：默认模式加 `--sandbox` 实测照样能在工作目录里新建文件。
- `--mode accept-edits` 允许改文件，也会跑命令。再加 `--sandbox` 会把命令拦掉；实测命令被拦以后整轮直接结束、没有交回结果，所以用 `--sandbox` 时任务书里要写明"不要运行任何命令"。
- `agy --help` 里还有 `--settings <文件>`（只对本次会话生效的设置），可以用来细调放行规则，字段以官方文档为准。

**被拒绝以后（实测踩过的坑）：** 无头模式没法弹窗询问。需要权限的一步（读 `.git` 这类受保护路径、计划模式下想改文件）会被自动拒绝，而且整轮常常就此结束：`status` 仍是 `SUCCESS`，`response` 却是空的，另带一个 `denied_actions` 字段；或者报 `headless mode cannot prompt`。处理办法是用 `--conversation <会话号>` 接着这个会话，告诉它跳过那一步直接交付，它不用从头再读（实测一次 445 秒没交回结果的审阅，续接后 213 秒交回）。计划模式下最常见的原因是它想用终端命令读文件（`cat`、`ls`、`grep`），这在计划模式里一律被拒。所以只读任务书里要写明"不要运行终端命令，用自带的文件工具读；不要读 .git"，脚本加的说明里已经写了。报错原话会建议加 `--dangerously-skip-permissions`，别加：那等于放开所有权限，只读就没了。

**模型和力度（1.5.28 版实测）：** 用 `agy models` 列出全部模型。

| 场景 | 写法 |
|---|---|
| 大多数活 | 不写 `--model`（默认 `gemini-4-neon-high`） |
| 最难的：安全审计、对抗式复核、复杂系统的第二意见 | `--model gemini-4-carbon-high` |
| 快的杂活：脚手架、补单测、改文档、小脚本 | `--model gemini-4-hydrogen-medium` |
| 多文件功能开发、重构（Neon 规划、Hydrogen 执行） | `--model gemini-pro-orchestrator-neon` |
| 想得更深 | `--model gemini-4-neon-xhigh`，或者不写模型只加 `--effort xhigh` |
| 省自己的 Claude 额度 | `--model claude-opus-5-5-high`（谷歌那边单独的额度池；仍是 Claude，不算异构复核） |

**写法规则：** 名字里已经带档位的（`…-high`）不能再加 `--effort`，会直接报错。要用 `--effort` 就写不带档位的名字（`--model gemini-4-hydrogen --effort low`）。Carbon 只有 low / medium / high 三档。

**多模态：**
- 图片、PDF、视频、音频都能直接读：在任务书里写"用 read_file 读 <绝对路径>"。
- **读 mp4 只拿到画面，拿不到声音。** 要听声音，先抽音轨，再把视频和音频一起交给它：
  ```bash
  ffmpeg -v error -y -i input.mp4 -vn -ac 1 -ar 16000 -b:a 48k input.mp3
  ```
- 无头生成图片时，图片先存在 `~/.gemini/antigravity-cli/brain/<会话号>/` 下。复制到目标位置这一步在无头模式下常被拒，回答里也可能只说"正在生成"，所以要按会话号去那个目录里取最新一张。

**额度和坑：**
- `agy usage` 查额度：Gemini 有短周期和每周两个上限；Claude/GPT 模型是另一个额度池。
- 多子代理、swarm、Orchestrator 会成倍消耗额度，真需要并行时才用。
- Neon 慢、输出长：单价便宜，按成品算未必省。
- 有用户报告 print 模式遇到 400 错误会静默挂住，一定要设超时（脚本默认 30 分钟）。
- 不要把 agy 接进第三方代理框架当模型后端（有人这样做之后被封号，原因未确认）。直接调官方命令行没问题。

## claude（Claude Code 命令行）

**准备：** 安装 Claude Code，在终端里登录一次。

**命令：**

```bash
# 只读
claude -p "<任务书>" --output-format json --permission-mode dontAsk \
  --allowedTools Read Glob Grep --disallowedTools Bash NotebookEdit WebFetch WebSearch
# 允许改文件：--allowedTools 里加上 Edit Write
# 选模型和力度：--model opus|fable|sonnet|haiku  --effort low|medium|high|xhigh|max
# 接着之前的会话：--resume <session_id>
```

- 返回的 JSON：`result` 是答案，`is_error` 为真表示失败，`session_id` 是会话号。
- `dontAsk` 模式会直接拒绝所有没放行的工具，适合无人值守。上面默认不给 Bash，验证交给主控来做。
- 选哪个模型见 routing.md 的 Claude 家族一节。

**后台或经 SSH 调用时的登录（实测踩过的坑）：**
- 后台进程或 SSH 会话常常读不到系统钥匙串，表现为 `Not logged in` 或 `401 OAuth access token is invalid`。
- 解决：在终端运行 `claude setup-token`，在浏览器里授权，拿到以 `sk-ant-oat01-` 开头的长期令牌。然后把它放进环境变量 `CLAUDE_CODE_OAUTH_TOKEN`，或者存进一个只有你自己能读的文件（权限 600），再让 `COLLAB_CLAUDE_TOKEN_FILE` 指向这个文件。
- **令牌在终端里会折成两行，复制时要几行一起选中。** 只复制第一行会得到半截令牌，表现就是 401。存好后先派一单小活试一下。
- 不要把令牌贴进任何对话。

**嵌套调用：** 在 Claude Code 里面再调 `claude -p` 时，要先清掉宿主会话的环境变量（`CLAUDECODE`、`CLAUDE_CODE_*` 等，长期令牌除外），否则子进程会被当成同一个会话的一部分。脚本已经做了这一步。

## codex（OpenAI Codex 命令行）

**准备：** 安装 Codex 命令行，运行 `codex login` 登录；或者设置环境变量 `CODEX_API_KEY`。

**命令（参数按 0.167 版的 `codex exec --help` 核对过）：**

```bash
codex exec --skip-git-repo-check -C <目录> -s read-only -o answer.txt "<任务书>"        # 只读
codex exec --skip-git-repo-check -C <目录> -s workspace-write -o answer.txt "<任务书>"  # 允许改文件
# 选模型：-m <模型>；力度：-c model_reasoning_effort="high"
# 接着之前的会话：codex exec [上面的选项] resume <会话号> "<返工意见>"
```

- `-o` 把最后一条回答写进文件，比解析终端输出可靠。会话号在输出开头的 `session id:` 一行。
- 需要结构化结果时可以加 `--output-schema <JSON Schema 文件>`。
- 改文件模式下，Codex 自己会在沙箱里跑命令。如果你要求"不跑测试"，要在任务书里写明。
- 报 `model is not supported when using Codex with a ChatGPT account` 时，说明配置里的默认模型对你的账号不开放，用 `-m` 换一个能用的。

## Grok（实时信息）

本仓库没有内置 Grok 执行者，因为没有通用的官方命令行。接入办法有两种：
1. 用 xAI 的 API 写一个小脚本：从参数接收问题，把答案打印到标准输出，退出码 0 表示成功。然后按下面"自定义执行者"的格式登记。
2. 如果你已经有能自动收发的 Grok 机器人或桥接工具，同样包一层命令行，再登记成自定义执行者。

接口约定很简单：**命令行收任务书，标准输出给答案，退出码 0 表示成功。**

## 自定义执行者

在 `~/.multi-model-collab/workers.json` 里登记（也可以用 `--workers-file` 指定别的文件），同名的会覆盖内置配置。完整例子见 `scripts/workers.example.json`。

| 字段 | 必填 | 含义 |
|---|---|---|
| `bin` | 是 | 命令名或绝对路径 |
| `cmd` | 是 | 基本命令，`{bin}` `{prompt}` `{cd}` `{out_file}` 会被替换 |
| `parse` | 是 | 怎么取答案：`text`（标准输出）、`file`（读 `{out_file}`）、`agy`、`claude`（按它们的 JSON） |
| `ask_args` / `edit_args` | 否 | 只读和改文件模式各自追加的参数；没有 `edit_args` 就只能做只读任务 |
| `model_args` / `effort_args` | 否 | 用 `{model}` / `{effort}` 占位 |
| `resume_args` | 否 | 用 `{session}` 占位 |
| `file_list` | 否 | 设为 `true` 时，只读和审阅单后面自动附上项目文件清单（给不能自己列目录的执行者用） |
| `ask_note` | 否 | 只读和审阅时额外给这个执行者的说明，字符串或 `{"zh": …, "en": …}` |
| `add_dir_args` | 否 | 任务书太长落盘时，让执行者能读那个目录，用 `{dir}` 占位 |
| `tail` | 否 | 放在最后的参数，比如任务书本身 |
| `family` | 否 | 模型家族，背靠背复核时用来提醒"两家是同一家" |
| `efforts` | 否 | 允许的力度列表 |
| `env` | 否 | 写 `claude` 表示要清掉 Claude Code 宿主的环境变量 |
