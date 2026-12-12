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

**改默认模型：** 在 `~/.gemini/antigravity-cli/settings.json` 里加一项 `"model"`，填 `/model` 菜单里的显示名，比如 `"model": "Gemini 4 Neon (XHigh)"`（1.5.30 版实测生效）。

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

**命令（参数按 0.177.3 版的 `codex exec --help` 核对过，作者实测跑通）：**

```bash
codex exec --skip-git-repo-check -C <目录> -s read-only -o answer.txt "<任务书>"        # 只读
codex exec --skip-git-repo-check -C <目录> -s workspace-write -o answer.txt "<任务书>"  # 允许改文件
# 选模型：-m <模型>；力度：-c model_reasoning_effort="high"
# 接着之前的会话：codex exec [上面的选项] resume <会话号> "<返工意见>"
# 附图片、视频或音频：-i <文件>（可以写多个）
# 联网搜索：codex --search exec …（--search 写在 exec 前面）
```

- `-o` 把最后一条回答写进文件，比解析终端输出可靠。会话号在输出开头的 `session id:` 一行。
- 需要结构化结果时可以加 `--output-schema <JSON Schema 文件>`。
- 改文件模式下，Codex 自己会在沙箱里跑命令。如果你要求"不跑测试"，要在任务书里写明。
- 报 `model is not supported when using Codex with a ChatGPT account` 时，说明配置里的默认模型对你的账号不开放，用 `-m` 换一个能用的。
- 0.177.3 版的默认模型是 GPT-6.3 Astra，力度可选 low、medium、high、xhigh、max、ultra、persistent。
- **看视频、听音频（0.177.3 实测）：** `-i` 原本是附图片的参数，附 mp4、mp3 也能用，画面和声音它都能直接读。不附件、只在任务书里写文件路径也行，它会自己处理；经 `collab.py` 只读派单就是这样，实测答对。中文语音和其他平台没测。
- **联网搜索：** 加 `--search` 用实时搜索，或在 `config.toml` 里设 `web_search = "live"`；不设时用的是缓存的搜索结果（官方文档）。`collab.py` 没有封装这个开关，需要时直接调命令行。

## grok（Grok 实时信息调研）

内置的 `grok` 执行者调用随附的 `scripts/grok_research.py`：把调研题经 Grok Bot 例程的 Webhook 发过去，Grok 查完把回答写进你电脑上的一个文件，脚本读到后打印出来。主控像派别家一样派：

```bash
python3 "$S" run grok "X 上这周怎么评价某某新版本？要 5 条有代表性的帖子，附链接和发帖时间"
```

- 适合 X（推特）上的讨论、新闻热点、政策和法规动态、舆情、竞品动态。
- 只读，而且读不到你的项目文件：要它参考的内容直接写进任务书（敏感材料不写）。
- 一般几分钟到十几分钟回来（作者实测 5 到 15 分钟）。经 `collab.py` 派单时，等到派单超时（`--timeout`，默认 30 分钟）前 30 秒；单独用 `grok_research.py` 时等 20 分钟；环境变量 `COLLAB_GROK_WAIT` 可以改。没等到时结果里有调研单号和 `collect` 命令，过一会儿再收，**不要重发**：题已经发出去了，Grok 在云端照样查，重发只会多占每小时的次数。

**准备（每台电脑做一次）：**

1. **订阅。** Grok Bot 包含在 X Subscription 的 Premium、Super、Ultra 套餐里，Plus 和免费版没有；老的 Grok Build 付费个人套餐和 Teams 也带（官方 FAQ，2026-12-11 核对）。例程和 Webhook 触发器的文档没写要更高的档位，按理所有带 Grok Bot 的套餐都能用，**待确认**。
2. **装桌面端。** 在跑主控的这台电脑上装 Grok Bot 桌面端并登录（macOS、Windows、Linux 都有）。
3. **允许它在这台电脑上执行。** Grok 要在你电脑上把回答写进文件，例程本身跑在 Grok 的云端，写本机文件要经桌面端。设置在桌面端 Settings → Computer → Your computer → Execution on this computer，默认是 Ask every time（每条命令都要你批准）。例程是无人值守跑的：官方说后台工作弹出的批准卡 30 分钟后过期、那一步不执行，本机执行是不是同样处理，文档没写，**待确认**。想全自动就要设成 Always allow。**这等于允许这个 Bot 在你电脑上跑命令**，只对专门用来调研、你信任的 Bot 这样设；不想放开就用下面的 xAI API 接法。
4. **建例程。** 建一个专门接调研的 Bot（不要和管别的事的 Bot 混用），在对话里让它建一个例程、加上 Webhook 触发器，例程指令贴这段：
   ```
   这个例程由 Webhook 触发。请求体是 JSON：task_id（调研单号）、title（标题）、text（调研题和调研规矩）、reply_to（回答文件在我电脑上的绝对路径）。
   照 text 去查，查完用 Markdown 把完整回答写进 reply_to 那个文件（UTF-8），然后结束。
   写不了我电脑上的文件时，把回答发在这个对话里，并附一个名叫 <task_id>.md 的文件。
   除此之外不做别的事：不改我电脑上的其他文件，不对外发消息，不花钱。
   ```
5. **拿地址和 key。** 在桌面端打开这个例程，Webhook 一栏里有 POST 地址和 key，各有复制按钮。
6. **存到本机。** 在你自己的终端里运行下面的命令，按提示粘贴（key 不显示）。**地址和 key 不要贴进任何 AI 对话。**
   ```bash
   python3 <本技能目录>/scripts/grok_research.py setup
   ```
   存在 `~/.multi-model-collab/grok.json`，权限 600。也可以改用环境变量 `COLLAB_GROK_URL` 和 `COLLAB_GROK_KEY`，环境变量优先。
7. **试一下。** `collab.py doctor` 里 grok 一行显示"已配置"；再派一单 `run grok "只回复 OK，不用查资料"`。

**脚本做了什么：**
- 发出的 JSON 有 `task_id`、`title`、`text`、`reply_to` 四个字段。官方只说 JSON 请求体会和例程指令一起交给 Bot，没规定字段名；这四个字段是本仓库的约定，靠第 4 步的例程指令解释。
- `text` 是任务书加一段调研规矩：出处链接和查询日期、X 帖子链接和发帖时间、拿不准写"待确认"、只写回答文件、不对外发、不花钱。
- 回答文件在 `~/.multi-model-collab/grok/<调研单号>.md`，目录只有你自己能读。
- Grok 没写成文件时，脚本会去本机 Grok Bot 桌面端的聊天缓存里，找附了 `<调研单号>.md` 的那一轮回答。**这个缓存格式没有公开文档**，是作者在 macOS 版上看出来的，桌面端升级后可能失效；失效时只是收不回，不会出错。缓存位置可用 `COLLAB_GROK_CACHE_DIR` 指定。
- 只发 https（http 只允许发到本机回环地址，且不走代理），不跟跳转（免得 key 被带到别的网址）。地址和 key 不打印、不写进记录目录，也不传给别的执行者；报错原文里出现地址或 key 会先抹掉。
- 回答文件只读普通文件，不跟符号链接，最多读 2 MB：Grok 读的网页和帖子不可信，万一被诱导把回答文件做成指向密钥的链接，也读不出东西。
- 官方限额：每个例程每小时 200 次，所有例程合计每小时 300 次，超了不重试。

**单独用和退出码：**

```bash
python3 <本技能目录>/scripts/grok_research.py ask "<调研题>"       # 发题并等回答
python3 <本技能目录>/scripts/grok_research.py collect <调研单号>    # 过一会儿再收
python3 <本技能目录>/scripts/grok_research.py check                 # 看配好没有（不打印地址和 key）
```

退出码：0 收到回答；3 题已发出、还没收到回答（输出里有 `collect` 命令）；5 没发出去（地址、key、限额、网络）；2 没配置或用法不对。

**待确认：**
- 例程和 Webhook 触发器是不是所有带 Grok Bot 的套餐都能用。
- 无人值守的例程要在本机写文件时，桌面端是否必须开着。作者在 macOS 上用同样请求格式的自用版本，2026-12-10 连续 3 次都把回答写回了本机文件（当时没有专门记录桌面端开没开）。本仓库的 `grok_research.py` 只用假 Webhook 测过，没有接真的 Grok 跑过。
- Windows、Linux 上没有实测。

### 备选：用 xAI API 写一个小脚本

不想装桌面端、不想放开本机执行时，可以直接调 xAI API。要在 console.x.ai 建 API key，按量计费；Grok 或 X 的订阅能不能抵 API 费用，官方文档没写，**待确认**。xAI 的网页搜索和 X 搜索是 Responses API（`https://api.x.ai/v1/responses`）里的内置工具 `web_search`、`x_search`，由 xAI 在服务端执行。

价格（官方定价页，2026-12-11 核对）：`web_search` 每千次 5 美元；`x_search` 按抓到的内容计，每千条帖子 5 美元、每千个用户资料 10 美元；另按模型 token 计费（grok-4.7 每百万 token 输入 2 美元、输出 6 美元，提示超过 20 万 token 后翻倍）。

把下面的脚本存成 `~/bin/grok-api` 并加上执行权限（`chmod +x ~/bin/grok-api`），在环境变量里设 `XAI_API_KEY`，再按 `scripts/workers.example.json` 里的 `grok-api` 登记成自定义执行者，派单用 `run grok-api "调研题"`。Windows 上把 `bin` 写成 `py`，`cmd` 写成 `["{bin}", "C:/路径/grok-api", "{prompt}"]`。

```python
#!/usr/bin/env python3
"""grok-api：用 xAI API 查实时信息（网页搜索 + X 搜索）。参数是问题，打印回答，退出码 0 表示成功。
需要环境变量 XAI_API_KEY（在 console.x.ai 创建）；可选 XAI_MODEL（默认 grok-4.7）。"""
import json
import os
import sys
import urllib.error
import urllib.request

RULES = ("\n\n每条结论给出处链接和查询日期；X 上的内容给帖子链接和发帖时间；"
         "拿不准的写「待确认」，不编数字、案例和引用。")


def main() -> int:
    key = os.environ.get("XAI_API_KEY", "")
    if len(sys.argv) != 2 or not key:
        print('错误：用法 grok-api "<问题>"，并先设环境变量 XAI_API_KEY', file=sys.stderr)
        return 2
    body = {"model": os.environ.get("XAI_MODEL", "grok-4.7"),
            "input": [{"role": "user", "content": sys.argv[1] + RULES}],
            "tools": [{"type": "web_search"}, {"type": "x_search"}]}
    req = urllib.request.Request(
        os.environ.get("XAI_BASE_URL", "https://api.x.ai/v1") + "/responses",
        data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=900) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as e:
        print(f"错误：HTTP {e.code} {e.read()[:300].decode('utf-8', 'replace')}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"错误：{e}", file=sys.stderr)
        return 1
    text = "".join(part.get("text", "")
                   for item in data.get("output", []) if item.get("type") == "message"
                   for part in item.get("content", []) if part.get("type") == "output_text").strip()
    if not text:
        print("错误：回答是空的", file=sys.stderr)
        return 1
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- 回答里默认带行内引用（`[[1]](网址)` 这种）。X 搜索还能限定账号和日期范围（`allowed_x_handles`、`from_date`、`to_date`），加在 `x_search` 那一项里，写法见官方文档。
- **未实测：** 作者没有 xAI API key，这个脚本没有真调过，只用模拟服务器按官方文档的请求和返回格式核对过。模型名按文档示例写的 `grok-4.7`，用前到 docs.x.ai 核对。
- `XAI_API_KEY` 放在环境变量里时，别的执行者也读得到；在意的话改成让脚本从只有你能读的文件里取。

出处：Grok Bot 的[例程触发器](https://docs.grok.com/grok-bot/routine-triggers)、[电脑和应用](https://docs.grok.com/grok-bot/computer-and-apps)、[审批与自动审核](https://docs.grok.com/grok-bot/security/approvals-and-auto-review)、[FAQ](https://docs.grok.com/grok-bot/faq)、[X Subscription 里的 Grok Bot](https://docs.grok.com/x-subscription/grok-bot)；xAI API 的 [X 搜索](https://docs.x.ai/developers/tools/x-search)、[网页搜索](https://docs.x.ai/developers/tools/web-search)、[定价](https://docs.grok.com/developers/pricing.md)。

**自己接别的 Grok 通道**（已有能自动收发的机器人或桥接工具）：包一层命令行，再按下面"自定义执行者"登记。接口约定很简单：**命令行收任务书，标准输出给答案，退出码 0 表示成功。** 登记成 `grok` 这个名字并写了 `cmd`，会整体替换内置的 grok。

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
| `env` | 否 | 写 `claude` 表示要清掉 Claude Code 宿主的环境变量，并交给它 Claude 长期令牌；写 `grok` 表示能拿到 Grok 例程的 Webhook 地址和 key（`COLLAB_GROK_URL`、`COLLAB_GROK_KEY`）。这两样别的执行者都拿不到 |

执行者的环境变量里另有 `COLLAB_DEPTH`（防止层层转包）、`COLLAB_LANG`（本次派单用的说明语言 zh 或 en）和 `COLLAB_TIMEOUT`（本单的超时秒数，执行者可以赶在超时前自己收手）。
