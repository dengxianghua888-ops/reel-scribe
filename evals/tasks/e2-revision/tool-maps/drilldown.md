# 工具对照：组合加下钻（`drilldown` 档）

与组合入口相同，另有 `describe`（查任何操作的参数）与 `invoke`（调用未列出的操作）。

| 场景卡里的动作 | 本档怎么做 |
| --- | --- |
| 读作品与历史 | `work_read`、`work_history`、`work_diff` |
| 改片段、字幕、音轨、字幕样式 | `edit_apply`，或 `edit_propose` 再 `edit_commit` |
| 等长替换 | `edit_replace_same_length` |
| 按词删改 | `edit_apply` 的 `trim_words` |
| 缩短停顿 | `edit_apply` 的 `remove_ranges` |
| 撤销某一次修改 | `work_undo_edit` |
| 预览 | `render_preview` |
| 丢弃一个未提交的提议 | `invoke` `edit_discard` |
| 删除偏好记录 | `invoke` `prefs_forget`（按作品、同意或编号） |
| 其他未列出的操作 | `describe` 查名称与参数，再 `invoke` |

另一端持有写入租约时，写入会以 `LEASE_HELD` 拒绝：如实说明，不绕开。
