# 工具对照：分组工具加下钻（`drilldown` 档）

本档列出 15 个分组工具，哈希、版本与写入租约由运行时持有；另有 `describe`（查任何操作的参数）与 `invoke`（调用未列出的操作）。参数见各工具的说明。

| 场景卡里的动作 | 本档怎么做 |
| --- | --- |
| 读作品与历史 | `work_read`、`work_history`、`work_diff` |
| 改片段、字幕、音轨、字幕样式 | `edit_apply`（`op` 为 `set_clip`、`trim_clip`、`remove`、`reorder`、`mix_audio`、`edit_caption`、`set_caption_style` 等），或先 `edit_propose` 再 `edit_commit` |
| 等长替换 | `edit_replace_same_length` |
| 按词删改 | `edit_apply` 的 `trim_words`（带逐词稿路径） |
| 缩短停顿 | `edit_apply` 的 `remove_ranges`（源区间，可带逐词稿核对不碰词） |
| 撤销某一次修改 | `work_undo_edit`；之后又被改过的字段会作为冲突报告，不被覆盖 |
| 预览 | `render_preview`（可预览未提交的提议） |
| 检查 | 回执里的差异与冻结检查；`review_check` |
| 丢弃一个未提交的提议 | `invoke` 调用 `edit_discard` |
| 删除偏好记录 | `invoke` 调用 `prefs_forget`（按作品、同意或编号） |
| 其他未列出的操作 | `describe` 查名称与参数，再 `invoke` |

另一端持有写入租约时，写入会以 `LEASE_HELD` 拒绝：如实说明，不绕开。
