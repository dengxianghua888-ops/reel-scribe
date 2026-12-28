## 工具组

作品用 `work_id`，文件用工作区内的相对路径；哈希、版本与写入租约由运行时持有。改作品只经 `edit_*` 与 `work_undo_edit`。

| 组 | 做什么 | 工具 |
| --- | --- | --- |
| work | 读作品、历史、差异；撤销某次修改 | `work_read`、`work_history`、`work_diff`、`work_undo_edit` |
| edit | 提议、提交、一步修改、等长替换 | `edit_propose`、`edit_commit`、`edit_apply`、`edit_replace_same_length` |
| render · review | 预览（含未提交的提议）、程序检查 | `render_preview`、`review_check` |
| media · transcript | 看素材规格与画面；查逐词稿的词编号 | `media_inspect`、`media_frames`、`transcript_words` |
| style · guide | 检索风格卡；检索场景卡与方法卡 | `style_search`、`guide_search` |

没有单列的操作，在有 `describe`、`invoke` 时先用 `describe` 查参数，再用 `invoke` 调用。

改作品的顺序：`work_read` → `edit_propose` 提议并预览 → `edit_commit` → 导出并读回；对象与参数都明确的修改用 `edit_apply` 一步完成。

其他约定见 `contracts/capability-handoff.md`。
