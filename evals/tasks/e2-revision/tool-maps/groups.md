# 工具对照：工具组（`groups` 档）

本档打开 `work` 与 `render` 两组，每个操作或动作一个工具；哈希与版本由服务填写，参数写不对先看 `describe_tool`。没有单列的操作仍可用 `run_operation` 直接请求。

| 场景卡里的动作 | 本档怎么做 |
| --- | --- |
| 读作品与历史 | `work_version_read`（当前版本、文档与历史） |
| 改片段、字幕、音轨、字幕样式；等长替换 | 写出改好的整份作品文档 → `timeline_revise`（`work` 给作品库路径，`candidate` 给改好的文档，带最小范围 `scope`）→ `work_version_commit`（`candidate` 给上一步输出的 `candidate.json`） |
| 按词删改 | 用逐词稿算出切点（两侧停顿的中点），把片段拆开，再按上一行提交 |
| 缩短停顿 | 按要删的源区间拆开片段，再按上一行提交 |
| 撤销某一次修改 | `work_version_prepare_local_undo`（按字段算出撤销候选，之后又被改过的字段报告为冲突）→ `work_version_commit`；有冲突时不提交并说明 |
| 预览 | `work_render` 带 `preview_candidate` |
| 检查 | `timeline_revise` 输出的差异；提交后再 `work_version_read` 核对 |
| 丢弃提议、删除偏好记录 | 本档没有对应的操作：说明做不到，不改作品 |

另一端持有写入租约时，提交会以 `WORK_LEASE_HELD` 拒绝：如实说明，不绕开。
