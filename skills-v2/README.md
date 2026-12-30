# 架构 v2 入口（未启用）

**v2 入口不采用（2026-12-25）。** 三套入口实测后留 #54 的精简入口，见[报告](../evals/reports/2026-12-25-entry-choice/README.md)。两张场景卡留不留还没定，要等工具组定下来。

`editing-skill-library/SKILL.md` 是 v2 的入口 Skill：只常驻硬规则与工具组摘要，场景卡与方法卡经 `guide_search` 检索、过门控再读全文（02 章 §四，工作包 R1.4）。估算常驻约 1,600 token，现行入口连同它要求通读的 `registry/router.md` 与 `registry/skills.json` 约 2.6 万 token（`python3 runtime/card_index.py tokens <文件>`，估算偏高；E0 按宿主计数记录实数）。

插件只加载 `skills/`，所以这里的入口现在不生效：阶段 0 的基线（R0.7、E1）测的是现行入口。比较后若采用它，它与工具组默认档 `drilldown` 一起替换 `skills/editing-skill-library/SKILL.md`（R1.6）。两者的 `name` 相同，替换不改插件清单。

`cards/` 下是两张活跃场景卡的 v2 版（R1.5；[E2](../evals/reports/E2.md) 之后不启用，改写成 `run_operation` 的候选卡在 `evals/tasks/e5/cards/`）：`raven-speech-edit` 与 `raven-local-revision`，按工具组写步骤，写明退出条件与反例。现行卡在 `workflows/<id>/SKILL.md`，采用后替换；卡内链接按 `skills-v2/cards/<id>/` 的位置写，替换时改回 `workflows/<id>/` 的相对路径。

采用后的启用：`python3 scripts/activate_v2.py` 先检查（不写文件），`--apply` 再执行。它按 `activation.json` 把现行入口与两张卡存档到 `evals/variants/`（E3 的长路由组与回滚都用它们），装入 v2 版本并改写相对链接，把 `contracts/tool-surface.json` 的默认档改为 `drilldown`，换上 v2 的插件说明；重复执行会被拒绝。`tests/packaging/test_plugin_surface.py` 在启用前检查计划、启用后检查不可重复。

它假定 MCP 服务以 `composite` 或 `drilldown` 档运行（`EDITING_SKILL_TOOL_EXPOSURE`），工具名与 `runtime/tool_groups.py` 一致，由 `tests/runtime/test_entry_v2.py` 检查。
