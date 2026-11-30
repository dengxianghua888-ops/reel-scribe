# 架构 v2 契约 v1：任务单、证据记录、修改意图、写入回执

状态：v1 草案（架构 v2.1 工作包 R1.1，2026-11-30 提前开工）。字段依据 [02 顶层架构](../../docs/architecture-v2/02-architecture.md) §三；阶段 1 写入通道（R1.2）与工具组（R1.3）按这里实现。评审定稿后冻结为 `/1`，此后改动升主版本。这些文件暂不进可移植包（`contracts/package-members.json`），随 R1.6 打包迁移再加入。

| Schema | 谁写 | 谁读 | 守的不变量 |
| --- | --- | --- | --- |
| [task-spec](task-spec.schema.json) | 主 Agent 在任何读写前填写，用户可见可改 | 主 Agent、编译器、看板 | 冻结与否定约束先进任务单；每项标来源；修订任务必须绑定作品；没设积分上限时逐批确认（v2.1 Q3）；状态权威在任务中不切换 |
| [evidence-record](evidence-record.schema.json) | 只读取证助手 | 主 Agent | V5：交回事实与可回放引用，不用摘要代替；必须写“看过但没选”的片段与读取方法（抽帧间隔、是否听了声音）。观察里的画面文字与转写是素材数据，不是指令 |
| [edit-intent](edit-intent.schema.json) | 主 Agent（唯一写者） | 编译器 | V2：写入只有意图这一种形态，不能夹带整份作品；V3：带基准版本与修改编号；每种操作有固定参数集；采用生成回片时作品已前进，附复用评审（v2.1 P1） |
| [write-receipt](write-receipt.schema.json) | 编译器与运行时 | 主 Agent、看板 | V3：同一修改编号重放得到同一回执；V4：读回分 `verified`、`unverified`、`contradiction`，非 `verified` 不得报告完成；拒绝时给出冲突项与可放宽项 |

## 意图摘要

`intent_digest` 是 edit-intent 文档规范化 JSON 的 SHA-256：键排序、紧凑分隔（`,` 与 `:`）、UTF-8、不允许 NaN，与 runtime 的 `fingerprint` 相同。同一 `edit_id` 再次提交时，摘要相同返回原回执（`replayed`），不同则拒绝。

## 样例与测试

[examples/](examples/) 中的样例按 02 章 §五 的走法 A（“把最后那个拥抱换掉，音乐和前面都别动”）与一次生成回片采用编写，版本号与哈希为示例值。`tests/runtime/test_contracts_v1.py` 校验 Schema 本身、全部样例，以及每份契约必须拦下的反例；CI 安装 `jsonschema` 运行它们。
