# 即梦适配器能力表（R0.10 / 短剧 D0.3）

2026-11-29 · 状态：按文档与首次付费试拍记录整理；带“待实机”的项目须在装有命令行并已登录的机器上，用只读命令核对后改写。本会话没有那台机器，也没有发起任何付费调用。

依据：精品短剧仓库 `premium-short-drama/references/jimeng.md`（核查日 2026-11-23，通用版 `dreamina-canvas` 1.4.1，短剧版 `jimeng-novel` 1.0.10）；首次试拍的 `付费验证/登记桌15秒/execution/结算.json`、`deliveries/逐候选账本.json`。

## 一、首个适配器选 `dreamina-canvas`

首次试拍 24 条都经 `dreamina-canvas` 画布节点提交（网页流水名称 `seedance2.5_720p_output_canvas`，每条有 `submit_id` 与 `resource_id`）。`jimeng-novel` 有自己的项目、目录、key 与账本，以后另作一个适配器；两个入口的费用不相加。

## 二、对照 `ProviderCapabilities`

| 合同能力 | 依据 | 现状 | 适配器取值 | 待实机核对 |
| --- | --- | --- | --- | --- |
| `query_by_idempotency_key` | `node run --submit-id "$JOB_UUID"`；`operation wait "$JOB_UUID"` | 试拍已用 | 是；`submit_id` 作幂等键 | 同一 `submit_id` 重复 `node run` 时服务端是否去重（合同本身从不重发，这一项只影响事故排查） |
| `query_by_task_id` | 回执中的 `resource_id`；`resource download` | 试拍已用 | 是 | — |
| `cancel_supported` | 文档没有取消子命令 | 未见 | 否；取消只记意图 | `operation --help` 中是否有取消 |
| `hard_cost_cap` | `node quote` 报价；`node confirm --credit-ceiling` 返回确认凭证，`node run` 追加 `--credit-token` | 文档写到凭证，未写服务端是否按上限拒绝 | 否（预留只是本地记账） | `node confirm --help` 对 `--credit-ceiling` 的说明；若服务端按上限拒绝，改为是 |
| `currency` | 即梦积分 | — | `XJM`（私用代码），微单位为积分 × 10⁶ | — |
| 实扣费用 | `creditsAmount` 是提交时的预扣快照；网页流水按分钟与条数 | 试拍已用 | 终态费用先记未知、保留预留；按批流水结算 | 通用版能否按任务回读实扣（短剧版有 `credit get`、`credits.deducted`） |
| 结果身份 | `resource_id`、下载文件 SHA-256 | 试拍已用 | `output_id` 取 `resource_id`；`LOCAL_FIRST_BASELINE` | 服务端是否提供输出摘要 |

## 三、账单凭证怎样写

网页积分流水只给流水名称、分钟与条数，不给逐条 `submit_id`（`结算.json` 的 `source` 字段已写明）。每条任务一份 `generation-billing-evidence/1`：绑定任务、意图哈希、提供方、模型、币种 `XJM`、实际微单位费用，来源引用写同批流水的分钟、条数与单价，并注明“同批等额归因”。这与首次试拍复盘的口径一致。凭证文件的哈希只证明本地文件未变，不证明账单真实。

## 四、发单前检查用到的命令

| 检查 | 命令 | 说明 |
| --- | --- | --- |
| 当批报价 | `node quote` | 每个已保存的节点报价，合计为当批报价 |
| 当批预算 | 合同 `budget-create` | 没设总上限时按当批报价建等额预算，由下达任务的人确认 |
| 余额 | 网页余额；短剧版 `credit get` | 通用版的只读余额查询待实机核对；拿不到时由用户在确认时填写 |

## 五、实机核对清单

在装有两个命令行、已登录的机器上执行；只用帮助与查询类命令，不加 `--run`、不执行 `node run`、`node confirm`：

1. `dreamina-canvas --version`、`jimeng-novel --version`，记录版本；
2. `dreamina-canvas node run --help`、`dreamina-canvas operation --help`、`dreamina-canvas operation wait --help`；
3. `dreamina-canvas node quote --help`、`dreamina-canvas node confirm --help`；
4. 若有只读的余额或账单查询子命令，记录其 `--help`。

把输出原样存到 `docs/architecture-v2/reports/jimeng-fixtures/<版本>/`，作为适配器录制测试的输入；能力表按核对结果改写，并在本页顶部写明核对日期与版本。
