# 工具对照：原子直调（`atomic` 档）

本档只有 `diagnose_installation`、`list_skills`、`run_operation`。场景卡里的步骤按下表落到 `run_operation` 的请求；请求字段见 `list_skills` 列出的各原子 `SKILL.md`。

入口 Skill 里提到的 `work_*`、`edit_*`、`render_preview`、`guide_search`、`describe`、`invoke` 在本档都没有；入口硬规则第 7 条“不用 `run_operation` 改作品”在本档不适用，本档改作品就用它。

| 场景卡里的动作 | 本档怎么做 |
| --- | --- |
| 读作品与历史 | `work-version` 的 `read`（当前版本、文档与历史） |
| 改片段、字幕、音轨、字幕样式 | 写出改好的整份作品文档 → `timeline-revise`（带最小范围 `scope`）→ `work-version` 的 `commit`（`expected_version` 为读到的版本） |
| 按词删改 | 用逐词稿算出切点（两侧停顿的中点），把片段拆开，再按上一行提交 |
| 缩短停顿 | 按要删的源区间拆开片段，再按上一行提交 |
| 撤销某一次修改 | `work-version` 的 `prepare-local-undo`（按字段算出撤销候选，之后又被改过的字段报告为冲突）→ `commit`；有冲突时不提交并说明 |
| 预览 | `work-render` 带 `preview_candidate` |
| 丢弃提议、删除偏好记录 | 本档没有对应的操作：说明做不到，不改作品 |

另一端持有写入租约时，提交会以 `WORK_LEASE_HELD` 拒绝：如实说明，不绕开。
