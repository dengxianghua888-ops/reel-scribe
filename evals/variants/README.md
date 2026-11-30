# 试验用的对照变体

只在评测中安装，不随插件加载。

| 目录 | 用于 | 与正式版本的差别 |
| --- | --- | --- |
| `entry-ungated/` | E3 第二组“硬规则 + 检索” | 与 `skills-v2/editing-skill-library/SKILL.md` 只差门控一步：总读排名第一的候选全文 |

E3 三组：长路由（现行 `skills/editing-skill-library/SKILL.md`，要求通读路由与注册表）；硬规则 + 检索（本目录 `entry-ungated/`）；硬规则 + 检索 + 门控（`skills-v2/editing-skill-library/`）。后两组以 `drilldown` 档运行 MCP 服务，检索用 `guide_search`。差别只限门控段由 `tests/runtime/test_entry_v2.py` 检查。
