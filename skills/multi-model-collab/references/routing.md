# 模型画像与选型依据

> 数据截至 2026-12-12。模型几个月就换一代，用之前到出处核对一下；发现过时欢迎提 PR。
> "已核对"表示作者对照过原始页面；"第三方"表示来自开发者实测或社区榜单，没有逐一复现。

## 一、各家擅长什么

### Gemini 4 系列（经反重力 agy 调用）

| 能力 | 数据 | 来源 |
|---|---|---|
| 超长上下文检索 | GraphWalks：Gemini 4 Neon 95.2%，Claude Opus 5.5 66.8% | DeepMind 模型卡（已核对） |
| 视频理解 | LVBench：89.0% 对 83.7% | 同上（已核对） |
| 图表理解 | Chartography：73.5% 对 66.3% | 同上（已核对） |
| 上下文长度 | Neon 在 agy 里 512K | Antigravity 官方文档（已核对） |
| 找 bug | 开发者实测里 Neon 抓到了 Claude 漏掉的状态 bug，也漏了 Claude 抓到的；建议两边一起审 | 第三方 |
| 成块开发 | 照 issue 实现时边界覆盖更全，但代码冗长（输出 token 是 Claude 的 2–4 倍），会把明确排除的做法带回来 | 第三方 |
| 网页开发的人类偏好 | WebDev Arena：Claude 1,817，Neon 1,759（2026-12-06） | 第三方 |
| 写设计方案 | 一组实测里 Opus 第一，Neon 排第 7、8 | 第三方 |

agy 本机实测（作者，2026-12-10）：
- 能直接读图片、PDF、视频、音频，中文路径没问题。
- 读 mp4 只拿到逐秒画面，拿不到声音，要先抽音轨。音频文件能准确听写中文。
- 自带谷歌搜索。
- 能无头生成图片。

### Claude 家族

官方的建议是：大多数编码和知识工作从 Opus 5.5 起步，最有野心、开放式的活才换 Fable 5.2，范围清楚的活往下换 Sonnet 或 Haiku（Anthropic 选模型指南，已核对）。

| 模型 | 什么时候用 | 依据 |
|---|---|---|
| Fable 5.2 | 预计一小时以上的自主大活；把长流程一路做到成品；Opus 反复查不出根因的难题；关键架构决策；Opus 在高力度下返工两轮仍不达标 | 交付成品的远程工作类评测 41.3% 对 Opus 21.3%，代理式科研 74.6% 对 58.7%（Anthropic 发布文章）。官方文档点名它适合查根因、排查故障、做架构决策（已核对） |
| Opus 5.5 | 默认主力：方案、文档、数据分析、写作、网页开发、普通 bug、一般重构 | 知识工作类评分略高于 Fable；常规编码上 Opus 开 xhigh 和 Fable 开 high 打平，成本约一半；深度研究报告评测里 Fable 成本 2.9 倍、分数还低 1.9（Anthropic 系统卡和成本指南） |
| Sonnet 5.5 | 边界清楚的日常编码、批量改写、写测试 | 价格是 Opus 的一半；终端编码评测 70.6%，高于 Opus 的 66.4% |
| Haiku 5.5 | 搜文件、抽字段、分类、整理格式 | 价格很低；复杂编码不行 |

使用要点：
- Claude Code 里四个模型的默认力度都是 medium（已核对）。难活先把 Opus 提到 high 或 xhigh，再考虑换 Fable。
- Fable 跑长任务用 high。low 和 medium 下它更容易没做完就收工（官方提示指南，已核对）。
- 给 Fable 的任务书要写明三件事：做完整件事；只改该改的（列出全部改动）；哪些例行步骤不用问。官方提醒，规则和笔记里堆积的"先确认"会让它频繁停下来要批准。
- 订阅用户：Max 套餐里 Fable 最多能用每周额度的 50%，而且比其他模型耗得快（官方没给倍数）（已核对）。

### Grok

X（推特）上的讨论、新闻热点、政策和法规动态、舆情、竞品动态这类实时外部信息，交给 Grok。内置的 `grok` 执行者经 Grok Bot 例程的 Webhook 派调研题、自动收回答案（要先在 Grok Bot 里建例程、在本机存地址和 key）；不用 Grok Bot 的话，可以按备选办法直接调 xAI API。两种都见 workers.md。

- Grok 回来的是外部资料，不是定论。关键数字、法规条款、要对外用的说法，回原始出处核对；只有 Grok 一家这么说的，标明"来源：Grok 调研，未独立核实"。
- 一两次网页搜索就能确认的简单事实，主控自己查更快，不用派。
- 调研题只写要查的公开问题，不附内部材料。

### OpenAI / Codex（GPT-6.3 Astra，2026-12-11 发布）

| 能力 | 数据 | 来源 |
|---|---|---|
| 编码代理 | Terminal-Bench 4.1：GPT-6.3 Astra 67.3%，Claude Opus 5.5 和 Fable 5.2 都是 65.8%，Gemini 4 Neon 61.2%。代码迁移（Vals Code Migration v1.1）：89.6%，Opus 80.5%，Fable 85.8%，Neon 75.8% | OpenAI 发布文章（已核对） |
| 科研 | Terminal-Bench-Science 0.1：78.9%，Opus 63.3%，Fable 74.6%，Neon 70.5% | 同上（已核对） |
| 数据分析 | Data Science：51.0%，Opus 38.9%，Fable 43.5%，Neon 45.7% | 同上；这是 OpenAI 的内部评测 |
| 综合 | Artificial Analysis 智能指数 64.0，Fable 5.2 是 64.8，Neon 61.5 | 同上（已核对） |
| 研究生级理科题 | GPQA Diamond（不用工具）96.6%，比上一代 GPT-6.2 Astra 的 97.0% 略低 | OpenAI 系统卡（已核对） |
| 幻觉 | Artificial Analysis 测的知识类幻觉率 64%，Fable 5.2 是 59% | 第三方 |
| 长视频理解 | LVBench 90.6% | 第三方报道；OpenAI 页面提到这项评测，但没写分数 |
| 上下文 | Codex 里默认 272K token | Codex 0.177.3 的本机模型目录 |

Codex 本机实测（作者，2026-12-12，codex-cli 0.177.3，macOS）：
- 只读和改文件两种模式、`-o` 取答案、`resume` 续接都跑通；经 `collab.py run codex` 派单和 `--resume` 续接也跑通。
- 能看视频、听音频。测试用的是一段 12 秒的合成样片：两段画面各写一串字，配英文语音。用 `-i` 附上视频时，画面文字、切换时间和语音逐字都对；只在任务书里写路径、让它自己处理，也全对；`-i` 附 mp3，语音逐字全对。中文语音和其他平台没测。
- `codex --search exec …` 能联网搜索，实测自己查到了官方发布页。

使用要点：
- 写代码、推算、数据分析是它的强项；事实、数值、出处这类知识类回答要回原文核对。
- 官方系统卡提到，需要许可的场合它更容易不问就做下去。任务书的【范围】和【不做】要写清，改文件的单子回来必看 diff。
- GPT-6.3 Astra 的力度可选 low、medium、high、xhigh、max、ultra、persistent，默认 medium（本机模型目录）。persistent 用于长时间连续工作的活。
- 视频和音频理解是按套餐逐步开放的（Plus、Pro、Business、Enterprise 等），同一个账号在 ChatGPT 和 Codex 里也可能不一样（OpenAI 帮助中心的更新说明，已核对）。
- 它和 Claude、Gemini 都不同家，适合当背靠背复核里的又一家。

## 二、跨家族分工的原则

1. 先按上面的强项挑最合适的一家，再看额度调整。
2. 关键产出（关键代码、对外文稿、重要方案、数字和法规结论）至少两家不同的模型背靠背各看一遍。**同一家的两个模型（比如 agy 里选的 Claude，和你自己的 Claude）不算异构复核。**
3. 边界清楚、好检查的小活，交给另一家的快模型（比如 agy 的 Hydrogen），或者宿主家族的小模型。作者的做法是前者，这样也顺便分摊了额度。
4. 几分钟能自己做完的不派：写任务书、等结果、审结果的成本比自己做还高。

## 三、看额度再定

| 情况 | 怎么调 |
|---|---|
| 某家的周额度用了八成以上 | 那家只接非它不可的活，其余挪给有余量的一家 |
| 短周期额度（比如 5 小时窗口）快满了 | 不急的活先放一放，急的交给别家 |
| 想用最贵的模型（Fable 一类） | 先看它单独的上限，紧了就先问用户 |
| 你当主控的那家紧了 | 换到额度宽裕的一家开工当主控：主控自己最费额度 |
| 几家都紧 | 停下来告诉用户，按轻重排队 |

查额度的办法：`agy usage`；Claude Code 输入 `/usage`；Codex 输入 `/status`。具体以你的版本为准，脚本里的 `doctor --quota` 能查 agy。在一家的宿主里一般看不到别家的额度（比如在 Codex 里查不到 Claude 的用量），换边之前自己看一眼。

## 出处

- DeepMind Gemini 4 Neon 模型卡：https://deepmind.google/models/model-cards/gemini-4-neon/
- Antigravity 模型说明：https://antigravity.google/docs/models/
- Anthropic 选模型指南：https://platform.claude.com/docs/en/about-claude/models/choosing-a-model
- Claude Fable 5.2 发布文章：https://www.anthropic.com/claude-fable-and-mythos-5-2
- Fable 5.2 / Mythos 5.2 系统卡：https://www.anthropic.com/document/claude-fable-5-2-mythos-5-2-system-card
- 成本与能力取舍：https://platform.claude.com/docs/en/about-claude/models/optimizing-for-cost-and-intelligence
- Fable 5.2 提示指南：https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-fable-5-2
- Claude Code 模型设置：https://code.claude.com/docs/en/model-config
- 订阅里的 Fable 额度：https://support.claude.com/en/articles/15424964-claude-fable-models-on-your-plan
- WebDev Arena：https://lmarena.ai/leaderboard/webdev
- GPT-6.3 Astra 发布文章：https://openai.com/index/introducing-gpt-6-3-astra/
- GPT-6.3 Astra 系统卡：https://deploymentsafety.openai.com/gpt-6-3-astra
- ChatGPT 更新说明（视频、音频理解的开放范围）：https://help.openai.com/en/articles/6825453-chatgpt-release-notes
- Codex 联网搜索：https://learn.chatgpt.com/codex/web-search
- Artificial Analysis 对 GPT-6.3 Astra 的评测（第三方）：https://artificialanalysis.ai/articles/gpt-6-3-astra-new-number-two-intelligence
- VentureBeat 的发布报道（LVBench 分数，第三方）：https://venturebeat.com/technology/openai-launches-gpt-6-3-astra-with-native-audio-video-perception-and-24-hour-persistent-mode
