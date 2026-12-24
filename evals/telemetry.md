# 成本分母的采集口径（R0.4）

不变量 V10 要求每个任务记录 token、调用数、时长、积分与人工介入时间。MCP 服务看不到模型的 token，所以每一项写明从哪里来；拿不到的记 `NOT_RECORDED`，不按零计。

| 字段 | H4 批跑（[harness](harness/README.md)） | H1 交互使用 | 核对状态 |
| --- | --- | --- | --- |
| 时长 | 批跑器计时（宿主进程起止） | 宿主会话日志 | — |
| token（输入、输出、缓存） | Codex：`codex exec --json` 每个 `turn.completed` 的 `usage`，逐轮相加（`host.usage: codex-jsonl`） | 宿主的用量导出或会话日志 | Codex 字段按其源码 `codex-rs/exec/src/exec_events.rs` 核对（2026-11-30 读取） |
|  | Claude Code：`claude -p --output-format json` 或 `stream-json` 的结果对象（`type: result`）中的 `usage`（`host.usage: claude-json`） |  | 按 CLI 2.1.357 的实际输出核对（2026-12-24，配本地假模型）：`usage` 是全程累计。`input_tokens` 不含缓存部分，批跑器加上 `cache_creation_input_tokens` 与 `cache_read_input_tokens` 再记，与 Codex 的口径一致 |
| 金额 | Claude Code 的 `total_cost_usd` | — | 文档已写明 |
| 工具调用数 | Codex：`item.completed` 中 `command_execution`、`file_change`、`mcp_tool_call`、`collab_tool_call`、`web_search` 计数，另单列 `mcp_tool_call`，以及其中 `status` 为 `failed` 的次数（`mcp_tool_calls_failed`；宿主拒绝审批的调用只在这里看得出来，进程照样以 0 退出） | MCP 服务侧计数 | Claude Code：`stream-json` 里的 `tool_use` 计数，名字以 `mcp__` 开头的另计，对应 `tool_result` 带 `is_error` 的计入失败；只输出 `json` 时没有这些事件，记 `NOT_RECORDED` |
| 写入相关调用数 | 从宿主输出里数（`evals/tasks/e2-revision/decide.py`，定义见 [E2](prereg/E2.md) §4） | MCP 服务侧计数 | 两种宿主的实际输出都已核对（2026-12-24，配本地假模型） |
| 积分 | 生成账本 `billing-record` | 同左 | — |
| 人工介入时间 | 实验记录人工填写 | 同左 | — |

E0 汇总只读这些记录，不手填；`NOT_RECORDED` 的运行在看板上单列。
