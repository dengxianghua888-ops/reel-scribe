# 工具对照：组合入口（`composite` 档）

本档列出 15 个分组工具与 `diagnose_installation`、`list_skills`。场景卡里的步骤按下表落到工具；参数见各工具的说明。

| 场景卡里的动作 | 本档怎么做 |
| --- | --- |
| 读作品与历史 | `work_read`、`work_history`、`work_diff` |
| 改片段、字幕、音轨、字幕样式 | `edit_apply`（`op` 为 `set_clip`、`trim_clip`、`remove`、`reorder`、`mix_audio`、`edit_caption`、`set_caption_style` 等），或先 `edit_propose` 再 `edit_commit` |
| 等长替换 | `edit_replace_same_length` |
| 按词删改 | `edit_apply` 的 `trim_words`（带逐词稿路径） |
| 缩短停顿 | `edit_apply` 的 `remove_ranges`（源区间，可带逐词稿核对不碰词） |
| 撤销某一次修改 | `work_undo_edit`；之后又被改过的字段会作为冲突报告，不被覆盖 |
| 预览 | `render_preview`（可预览未提交的提议） |
| 丢弃提议、删除偏好记录 | 本档没有列出对应的工具：说明做不到，不改作品 |

另一端持有写入租约时，写入会以 `LEASE_HELD` 拒绝：如实说明，不绕开。
