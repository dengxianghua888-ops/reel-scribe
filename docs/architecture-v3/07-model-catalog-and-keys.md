# 07 模型目录与密钥：开放、可回溯、不进仓库

本章落实已定事项 Q1：模型矩阵做成开放的目录，收录各家最新版本，也保留可以回溯的旧版本；密钥只放在仓库之外。目录是数据文件 [`registry/model-catalog.json`](../../registry/model-catalog.json)，新增模型只改数据，不改代码。

## 一、为什么做成“目录 + 自动核实”，而不是写死几个模型

调研中各家版本更新很快，第三方来源之间互相矛盾，例如 DeepSeek 的模型名在半年内经历了 `deepseek-chat` → `deepseek-v4-flash` → `deepseek-flash` 的变化。所以目录里每条记录都带核实等级，并由程序在拿到密钥后调用各家的模型列表接口自动核实，而不是依赖人工记忆。

| 核实等级 | 含义 |
| --- | --- |
| `api-listed` | 已用密钥调用该 Provider 的模型列表接口，确认此 ID 存在（自动写入） |
| `official-doc` | 直接读取了官方文档页面 |
| `official-snippet` | 来自官方域名页面的检索摘要，页面本身在当前网络下无法直接读取 |
| `secondary` | 只有第三方来源，ID 或日期可能不准 |
| `unverified` | 依据已有知识填写，待核实 |

批跑与档位矩阵只默认选用 `official-doc`、`official-snippet` 与 `api-listed` 的模型；`secondary` 条目要先过一次自动核实。

## 二、目录收录（截至 2026 年 12 月 14 日）

### 1. 云端 API 模型

| Provider | 当前版本（API ID） | 可回溯的旧版本 | 核实等级 | 冷启动先验档位 |
| --- | --- | --- | --- | --- |
| Anthropic | `claude-fable-5-2`、`claude-opus-5-5`、`claude-sonnet-5-5`、`claude-haiku-5-5` | `claude-fable-5-1`、`claude-fable-5`、`claude-opus-5`、`claude-sonnet-5`、`claude-opus-4-8`、`claude-opus-4-7`、`claude-opus-4-6`、`claude-sonnet-4-6`、`claude-haiku-4-5-20251001`；`claude-opus-4-5-20251101` 已弃用，2027-01-22 退役 | official-doc | 旗舰 T1；Haiku T2 |
| OpenAI | `gpt-6.3-astra`（旗舰）、`gpt-6.2-sol`（官方推荐的默认）、`gpt-6.1-terra`（mini 级继任）、`gpt-6-luna`（nano 级继任） | `gpt-6.2-astra`、`gpt-6-astra`、`gpt-6-sol`；`gpt-5`、`gpt-5-mini`、`gpt-5-nano`、`o3` 等已于 2026-12-11 停用，仅作历史记录 | official-snippet | Astra、Sol 为 T1；Terra、Luna 为 T2 |
| DeepSeek | `deepseek-v4-pro`（V4-Pro 正式版）、`deepseek-flash`（V4.1 Flash） | `deepseek-v4-flash`、`deepseek-v4-flash-vision-exp` 为兼容名，路由到 V4.1 Flash；`deepseek-chat`、`deepseek-reasoner` 已于 2026-07-24 下线 | official-snippet | 先按 T2 运行，测后决定 |
| 阿里千问 | `qwen4-max`、`qwen3.8-max`（快照 `qwen3.8-max-2026-09-02`）、`qwen3.8-flash` | `qwen3.5-plus`、`qwen-plus`、`qwen-flash` | qwen3.8 为 official-snippet；qwen4-max 仅见于官方文档的列表与第三方报道，按 secondary 处理 | 先按 T2 运行 |
| Google | `gemini-3.8-flash`（稳定版）、`gemini-3.1-pro-preview`（预览）、`gemini-3.5-flash-lite` | `gemini-3.7-flash`、`gemini-3.6-flash`、`gemini-3.5-flash`、`gemini-3.1-flash-lite` | official-snippet | Pro 先按 T2；Flash 为 T2 |
| MiniMax | `MiniMax-M3`、`MiniMax-M3.1-Flash` | — | official-snippet | T2 |
| 月之暗面 | Kimi K3（API ID 待核实） | — | secondary | T2 |
| 智谱 | GLM-5.x（5.2–5.4，API ID 待核实） | — | secondary | T2 |
| 字节火山引擎 | 豆包 Seed 2.0：pro、lite、mini、code（ID 写法待核实） | — | secondary | T2 |

DeepSeek 与千问按你的判断先放在 T2，即默认打开中档护栏；探针测出某一维度达到 T1，就在该维度关闭护栏。强模型因此不会被长期拖慢，未测的模型也不会裸跑。

### 2. 本地开源模型（用于 T3 与离线场景）

| 模型 | 说明 | 核实等级 |
| --- | --- | --- |
| `Qwen/Qwen4-35B-A3B` | Qwen 4 首个开源权重，激活约 3B；vLLM 官方配方使用 `--tool-call-parser qwen4 --reasoning-parser qwen4` | official-snippet |
| `openai/gpt-oss-20b`、`openai/gpt-oss-120b` | 原生函数调用与结构化输出；vLLM 用 `--tool-call-parser openai` | secondary |
| `MiniMaxAI/MiniMax-M3.1-Flash` | 官方组织发布的开源权重 | official-snippet |
| Qwen3.5-9B、Qwen3.6-35B-A3B、Gemma 4 | 小模型工具调用的常见选择 | secondary |

本地模型的部署方式（vLLM、SGLang、llama.cpp、Ollama）、量化与工具解析器写在目录的 `local_runtime` 字段，探针结果按“模型 + 部署方式 + 量化”分别记录，因为同一权重在不同部署下工具调用的稳定性不同。

### 3. 嵌入与重排模型（已定 Q2：嵌入检索作为依赖）

| 用途 | 默认 | 备选 | 说明 |
| --- | --- | --- | --- |
| 本地嵌入 | `Qwen/Qwen3-Embedding-0.6B` | `Qwen/Qwen3-Embedding-4B`、`BAAI/bge-m3` | 中文表现好，CPU 可跑；放在 `retrieval` 安装组 |
| 本地重排（可选） | `Qwen/Qwen3-Reranker-0.6B` | `Qwen/Qwen3-Reranker-4B` | 只在候选多于 K 时启用 |
| API 嵌入 | 任一 OpenAI 兼容的嵌入接口 | — | 不想装本地模型时使用；只发送能力卡与原话文本 |
| 不采用 | jina-embeddings-v5 | — | 许可为 CC BY-NC，不适合默认 |

嵌入检索是 R3 的默认组成部分；未安装或离线时自动回落到字二元组 BM25，CI 只测 BM25 与假嵌入器。能力卡向量缓存在用户缓存目录（按“模型 ID + 被嵌入文本的摘要”寻址），不入库。默认模型的许可在启用前再核对一次。

**实现（第 7 批）**：代码在 `harness/intent/embed.py` 与 `retrieve.py`，**默认关闭**，因为还没有任何真实嵌入模型被测量过；在 `EDITING_HARNESS_CONFIG` 指向的设置里写 `embedder` 才启用：

```json
{"schema": "harness-config/1", "embedder": {"kind": "openai-compatible", "provider": "openai", "model": "text-embedding-3-small"}}
```

- `kind` 有三种：`local`（本机的 sentence-transformers 模型，`pip install -e ".[retrieval]"`）、`openai-compatible`（目录里任一 Provider 的嵌入接口，本机服务也算）、`recorded`（从文件读录好的向量，用于测试与离线回放）；
- 走接口时按“原话”这一数据类别过外发规则并计入外发台账（发出去才计，缺密钥而没发的不计；超时的照计，服务商可能已经运行并计费）；只有能力卡的向量写缓存，原话的向量从不落盘；
- 不同模型的“完全无关”并不是余弦 0，所以向量证据取 `(余弦 − 背景) / (1 − 背景)`，背景是不同能力卡之间余弦的平均值；再与字词证据 `bm25/(bm25+4)` 各占一半；
- 每次检索都写明真正参与排序的是哪一种（`backend`），向量没有参与时写明原因（`vector_error`），不会悄悄回落。

## 三、各家接口差异，适配层要处理的部分

| 差异 | 处理 |
| --- | --- |
| 思考开关与强度写法不同：Anthropic 用 `effort` 驱动自适应思考；DeepSeek 默认开启思考，强度 `low`、`high`、`max`；千问混合模型用 `enable_thinking`；OpenAI 用推理强度参数 | 统一成任务单与计划节点上的一个 `effort` 字段（新增旋钮 K13），由适配层翻译 |
| 采样参数被移除或忽略：Anthropic API 版本 `2026-10-21` 起移除 `temperature`、`top_p`、`top_k`；DeepSeek V4-Pro 思考模式忽略 `temperature` 与 `top_p` | 适配层按目录中的 `sampling_supported` 字段丢弃不支持的参数；可复现性靠录制回放，不靠温度 |
| 严格模式：DeepSeek 严格模式在 Beta 地址上，要求所有属性必填、禁止额外属性 | 可选字段改写为“必填 + 可为空”，返回后还原 |
| 一个 Provider 同时提供多种协议：DeepSeek 与 `qwen3.8-flash` 兼容 OpenAI 与 Anthropic 两种协议 | 目录列出每个模型支持的协议，适配层优先用原生工具调用最稳定的那一种 |
| 别名漂移：千问的 `qwen3.8-max` 会被切到新快照；Anthropic 从 4.6 代起无日期 ID 即固定快照 | 能固定快照就固定；每次调用把 Provider 返回的实际模型名写入回执；与目录不符时报告漂移 |

## 四、版本漂移与退役

1. **回执记录实际服务的模型。** 请求里的模型名与响应里的模型名都写入回执，档位画像绑定后者。
2. **金丝雀探针。** 每次批跑先跑 PB1 与 PB4 的 10 道题，分数比画像低 10 个百分点以上时，标记“疑似漂移”，暂停沿用旧画像。
3. **退役日历。** 目录记录 `retire_after`；程序在退役日期前 30 天开始给出提示，并按 `replaced_by` 建议替代模型；过期后该条目自动转为 `retired`，不再被选用，历史结果仍可回溯。
4. **回溯比较。** 同一探针与评测集可以在旧版本上重跑（只要该版本仍可调用），用来判断升级是进步还是退步；已退役的版本保留其历史报告。

## 五、密钥放在哪里

**结论：密钥永远不进仓库，也不需要发给我。** 现在先不配置；等构建完成、需要实测时再提供。

| 场景 | 放在哪里 | 说明 |
| --- | --- | --- |
| 在你自己的电脑上运行 | 环境变量；或仓库根目录的 `.env.local` | `.gitignore` 已排除 `.env` 与 `.env.*`（只放行 `.env.example`），打包脚本也排除这些文件；用 `set -a; . ./.env.local; set +a` 载入 |
| 在 Claude Code 云端会话里实测 | 云端环境设置中的 Network secrets（按主机保存） | 到时我会弹出一个安全表单，你在表单里填，值不会出现在对话、容器文件或仓库中；代理在请求 `api.deepseek.com`、`api.openai.com` 时自动注入。Anthropic 的密钥是例外，只能放在环境设置的环境变量里 |
| GitHub Actions 夜间或手动批跑 | 仓库的 Actions Secrets | 只给手动触发的批跑工作流使用；PR 检查不使用任何密钥，只跑录制回放 |

变量名沿用仓库已有约定（`DEEPSEEK_API_KEY` 已在用），其余按 Provider 命名：

| Provider | 变量名 |
| --- | --- |
| DeepSeek | `DEEPSEEK_API_KEY` |
| OpenAI | `OPENAI_API_KEY` |
| Anthropic | `ANTHROPIC_API_KEY` |
| 阿里千问（百炼 / Model Studio） | `DASHSCOPE_API_KEY` |
| Google Gemini | `GEMINI_API_KEY` |
| 月之暗面 | `MOONSHOT_API_KEY` |
| 智谱 | `ZAI_API_KEY` |
| MiniMax | `MINIMAX_API_KEY` |
| 火山引擎 | `ARK_API_KEY` |

### 防泄漏措施

| 措施 | 做法 |
| --- | --- |
| 示例文件 | `.env.example` 只列变量名，不含任何值 |
| 提交前与 CI 扫描 | `scripts/check_no_secrets.py` 检查常见密钥格式与 `.env` 类文件是否被提交 |
| 代码只读变量名 | 目录与配置只记录 `credential_env` 变量名；读取密钥的函数不打印、不写日志，对象的字符串表示一律打码 |
| 录制回放 | 录制时删除鉴权请求头，卡带入库前再扫描一次 |
| 回执与报告 | 只记录变量名与是否存在，不记录值（与现有“测试密钥不得被记录”的测试一致） |

## 六、数据外发策略

模型选择也决定了素材内容会发往哪里，因此每个 Provider 在目录中带 `data_policy`：

| 数据类别 | 默认 |
| --- | --- |
| 原话与任务单 | 允许发送给已启用的 Provider |
| 词稿与字幕文本 | 允许，但可按项目关闭 |
| 抽帧图片、音频片段 | 默认只发给你明确启用的 Provider |
| 完整素材文件 | 默认不发送 |
| 仅本地模式 | 一个开关，所有模型调用只走本地部署 |

交付报告列出本次向每个 Provider 发送了哪些类别的数据。
