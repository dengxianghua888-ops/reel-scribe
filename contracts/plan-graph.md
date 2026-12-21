# 计划图合同 `plan-graph/1`（v3 编排层，第 3 批竖切）

本合同属于 v3 编排层（`docs/architecture-v3/04-orchestration.md`、`05-acceptance.md`），与执行器、验收门一样只在源码仓库中使用，不随插件包分发，也不改变任何 Skill 或原子操作的合同。实现：`runtime/plan_check.py`（静态检查）、`runtime/plan_executor.py`（串行执行器）、`runtime/acceptance.py`（A0–A4、A6 与验收报告）、`harness/plan/compile.py`（模板编译器）。

## 计划字段

| 字段 | 含义 |
|---|---|
| `schema` | 固定 `plan-graph/1` |
| `trace_id` | 追踪 ID：任务记录、计划、每张回执、`trace.jsonl` 与验收报告共用 |
| `task_spec_sha256` | 任务单的 `fingerprint`（与报告 `task_spec_digest` 相同） |
| `template` | `fast-path/<操作>` 或 `local-revision` |
| `delivery_mode` | 来自任务单：`ANALYZE`、`PLAN`、`EDITABLE`、`PRODUCE`、`REVISION` |
| `frozen_targets` | 冻结对象映射到本作品的 id：`clip_ids`、`caption_ids`、`audio_ids`、`tracks` |
| `frozen_notes` | 每个冻结对象是否映射成功；未映射的写明原因，不猜 |
| `budget`、`confirmations` | 付费节点需要预算与 `cf.paid-generation` 确认 |
| `assumptions`、`downgrades` | 编译器补的默认值与降级（例如没有固定时伸 helper 时显式选 `ffmpeg-atempo`） |
| `base` | 编译时读到的作品版本与文档摘要 |
| `nodes` | 节点列表，见下 |

## 节点字段

| 字段 | 含义 |
|---|---|
| `id` | 计划内唯一，字母数字、`-`、`_` |
| `op` | 运行时操作，或执行器节点：`source-snapshot`、`edit-propose`、`locate`、`choose`、`acceptance-gate`、`resolve-scenario` |
| `kind` | `mechanical`、`judgment`（问代理或模型）、`gate`（验收门）、`commit`（写作品） |
| `effects` | 由操作本身决定，计划只能如实声明：`read`、`run-dir`、`work`、`paid` |
| `params` | 字面参数，原样进入请求 |
| `inputs` | `{"名字": {"ref": "节点.输出", "type": 类型}}`，运行时绑定上游输出 |
| `outputs` | `{"名字": {"from": 来源, "type": 类型}}` |
| `writes` | 写入范围：每个键是 id 列表，或 `{"ref": "节点.输出"}`（绑定定位结果） |
| `after` | 只有顺序、没有数据的依赖（例如提交在 A3 门之后） |
| `role` | 渲染节点的 `preview` 或 `deliverable` |
| `gate`、`covers` | 门节点的门号与它覆盖的上游节点 |
| `intent` | 节点服务的任务单意图，报告据此判断意图是否完成 |
| `on_fail` | 本批只执行 `stop`：失败后其余节点记为 `NOT_RUN` |

输出来源：`result`、`result.<路径>`、`artifact:<文件>`（文件引用）、`artifact-json:<文件>`（文件内容）、`artifact-glob:<模式>`（多个文件引用）。类型：`json`、`number`、`text`、`media-ref`、`file-ref`、`file-refs`、`work-state`、`work-version`、`work-document`、`work-candidate`、`revision-diff`、`execution-plan`、`choice`、`gate-result`。执行器在绑定时再按类型核对一次。

## 六项静态检查

计划有任何错误都不执行。错误统一为 `{check, node, code, message, fix}`。

1. 交付模式：`ANALYZE`、`PLAN` 不含提交、付费或渲染；`EDITABLE` 不含 `deliverable` 渲染。
2. 冻结目标：字面写入范围不得碰冻结 id；提交节点必须声明 `writes`。绑定型写入在运行时绑定后再查。
3. 类型流：每个输入指向上游已声明的同类型输出；绑定型写入也必须指向已声明输出，并计入依赖。
4. 单写者：所有提交节点在同一条依赖链上。
5. 付费：预算、确认、批量规则与幂等键齐全。
6. 门覆盖：每个写作品、付费或交付渲染的节点都有一个在它之后、`covers` 列出它的门。

## 执行与追踪

- 运行时操作经 `editing_runtime.run` 执行，回执带 `trace: {trace_id, node_id}`（嵌套运行同样带上）。
- 执行器节点写 `executor-node-receipt/1`，字段与运行时回执相同：开始、结束、耗时、工具调用、状态、结果、追踪。
- 判断节点只把程序列出的选项交给代理；回答不在选项内即失败。判断记录写入 `plan-run.json` 与 `trace.jsonl`。
- 目录：`plan.json`、`trace.jsonl`、`plan-run.json`（`plan-run/1`：状态、失败节点、每节点记录、输出、判断、计数、墙钟时间）、`nodes/<id>/receipt.json`。

## 局部修订模板的约束

`edit-propose` 只应用代理给出的明确改动，不做决定：改动必须落在定位结果内（`EDIT_OUTSIDE_AUTHORIZED_TARGETS`），`same-length` 策略下片段时长不变（`EDIT_LENGTH_CHANGED`），素材只能取任务给出的（`EDIT_MATERIAL_UNKNOWN`）。与改动片段重叠的字幕和音轨进入复核范围（运行时 `*_REVIEW_SCOPE_REQUIRED` 的要求）；复核范围不等于允许改动，A3 仍按实际差异核对。

## 验收

门与报告见 `docs/architecture-v3/05-acceptance.md` 与 `contracts/acceptance-profiles/`。A5 内容检查（`runtime/content_checks.py`）只在验收配置把 A5 设为 `blocking` 时编进计划：`local-revision` 与 `produce` 是，`fast-path` 不是（快路径报告里 A5 为 `not_run`）。A5 门按 `params.checks` 逐项运行，每项给出 `passed`、`failed`、`not_applicable` 或带原因的 `not_run`；列入 `a5_observation_only` 的检查失败时改记为 `observation`，写进报告的观察项、不阻断（检出率不达标时的降级办法）。报告最多写“程序验收通过”，不写看听、内容或审美结论。
