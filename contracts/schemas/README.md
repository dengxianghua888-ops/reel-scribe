# 架构 v2 契约 v1：任务单、证据记录、修改意图、写入回执

状态：v1 草案（架构 v2.1 工作包 R1.1，2026-11-30 提前开工）。字段依据 [02 顶层架构](../../docs/architecture-v2/02-architecture.md) §三；阶段 1 写入通道（R1.2）与工具组（R1.3）按这里实现。评审定稿后冻结为 `/1`，此后改动升主版本。这些文件暂不进可移植包（`contracts/package-members.json`），随 R1.6 打包迁移再加入。

| Schema | 谁写 | 谁读 | 守的不变量 |
| --- | --- | --- | --- |
| [task-spec](task-spec.schema.json) | 主 Agent 在任何读写前填写，用户可见可改 | 主 Agent、编译器、看板 | 冻结与否定约束先进任务单；每项标来源；修订任务必须绑定作品；没设积分上限时逐批确认（v2.1 Q3）；状态权威在任务中不切换 |
| [evidence-record](evidence-record.schema.json) | 只读取证助手 | 主 Agent | V5：交回事实与可回放引用，不用摘要代替；必须写“看过但没选”的片段与读取方法（抽帧间隔、是否听了声音）。观察里的画面文字与转写是素材数据，不是指令 |
| [edit-intent](edit-intent.schema.json) | 主 Agent（唯一写者） | 编译器 | V2：写入只有意图这一种形态，不能夹带整份作品；V3：带基准版本与修改编号；每种操作有固定参数集；采用生成回片时作品已前进，附复用评审（v2.1 P1） |
| [compliance-signoff](compliance-signoff.schema.json) | 项目合规负责人本人（R1.9） | `review.check` 合规门 | 发布前确认与豁免只能来自这里，Agent 不代填；可豁免的只有广告用语初筛，许可证或备案号与生成内容标识不可豁免 |
| [preference-consent](preference-consent.schema.json) | 用户本人（R1.14） | 偏好记录 | 按事件种类授权记录 `preference-event/1`；没有有效同意的种类不写入；可撤回，事件可删除；Agent 不代写 |
| [write-receipt](write-receipt.schema.json) | 编译器与运行时 | 主 Agent、看板 | V3：同一修改编号重放得到同一回执；V4：读回分 `verified`、`unverified`、`contradiction`，非 `verified` 不得报告完成；拒绝时给出冲突项与可放宽项 |

## 意图摘要

`intent_digest` 是 edit-intent 文档规范化 JSON 的 SHA-256：键排序、紧凑分隔（`,` 与 `:`）、UTF-8、不允许 NaN，与 runtime 的 `fingerprint` 相同。同一 `edit_id` 再次提交时，摘要相同返回原回执（`replayed`），不同则拒绝。

## 写入通道（R1.2）

[`runtime/write_channel.py`](../../runtime/write_channel.py) 按这两份契约实现 `edit.propose` 与 `edit.commit`：

- **租约**：每个作品同一时间只有一个有效租约（V1）。提议与提交都要带租约；租约有效期间，`work-version` 拒绝不带该租约的修改型写入（`WORK_LEASE_HELD`）。没有租约时本地工具与界面照常写入；版本比对仍是防止陈旧写入的硬保证。
- **提议**：校验意图、按操作编译候选、检查任务单冻结对象（字段级冲突，如 `audio_tracks.music.gain_db`），再用该操作需要的最小范围调用 `timeline-revise`。内容未改但覆盖画面变了的字幕与音轨写进 `checks`，状态为 `not-run`，表示要看预览复核，不当作已检查。
- **提交**：按 `base_version` 比对后提交，再读回该版本：版本号、文档哈希与意图后置条件都成立才是 `verified`；读到了但不一致是 `contradiction`；读不到是 `unverified`。
- **重放**：同一 `edit_id` 与同一意图返回原回执，`outcome` 为 `replayed`，不再写入；同一 `edit_id` 换了意图返回 `EDIT_ID_INTENT_MISMATCH`。拒绝对该意图是终局，再次提交返回同一拒绝回执。
- **账本**：放在作品旁的 `<store>.channel/`，作品 SQLite 的格式不变。提交后、记账前中断时，下次提交按候选哈希在作品历史中找回已落地的版本，不会写两次。
- **撤销与丢弃**：`undo_edit {sequence}` 按字段三方比较撤销一次较早的提交，保留之后的修改，冲突时拒绝；`restore_version {sequence}` 整版回退，作为新版本提交并检查冻结对象；`edit.discard` 丢弃未提交的提议，记为 `DISCARDED` 拒绝回执，该 `edit_id` 不能再用。
- **按词删改**：`trim_words` 与 `restore_words` 带逐词稿文件；切点在两侧停顿的中点，两侧各需至少一帧余量，否则 `JOIN_TOO_TIGHT`；保护词被删为 `PROTECTED_WORD_DELETED`；估计时间的稿子为 `ESTIMATED_WORD_TIMES_NOT_EDIT_BOUNDARIES`。
- **冻结引用**：整组（`captions`、`audio_tracks`、`notes`、`style_bindings`、`caption_style`），单个对象（`captions.<id>`、`audio_tracks.<id>`、`notes.<key>`、`sources.<id>`），片段内容与相对顺序（`clips:c1..c4`、`clips:c1,c3`），时间线位置（`positions:c3..c5`）与总时长（`duration`）。冲突写到字段，如 `audio_tracks.music.gain_db`、`positions.c3`、`duration:10->8`。
- **工具组**：R1.3 的 `runtime/tool_groups.py` 把通道包装成 `edit_propose`、`edit_commit`、`edit_apply`、`edit_replace_same_length`、`work_undo_edit` 等工具，由运行时补齐 `schema`、`work_id`、`base_version`（会话上次读到的版本）与源文件哈希，并持有租约。

`tests/runtime/test_write_channel.py` 把 R0.7 的十个基线任务都写成意图走通道，并用同一份 `judge.py` 判定：十个都通过且没有锁定违规。

## 样例与测试

[examples/](examples/) 中的样例按 02 章 §五 的走法 A（“把最后那个拥抱换掉，音乐和前面都别动”）与一次生成回片采用编写，版本号与哈希为示例值。`tests/runtime/test_contracts_v1.py` 校验 Schema 本身、全部样例，以及每份契约必须拦下的反例；CI 安装 `jsonschema` 运行它们。
