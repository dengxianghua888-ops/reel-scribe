# 试验用的对照变体

只在评测中安装，不随插件加载。

| 目录 | 用于 | 与正式版本的差别 |
| --- | --- | --- |
| `entry-ungated/` | E3 第二组“硬规则 + 检索” | 与 `skills-v2/editing-skill-library/SKILL.md` 只差门控一步：总读排名第一的候选全文 |
| `no-pack/` | E6 的 B1-A“无包自由发挥” | 与 v2 入口同样的硬规则与工具组，去掉场景卡与方法卡一节与风格包操作，保留直接加组件；检索工具由 `EDITING_SKILL_HIDE_TOOLS` 隐藏（E6 决定 D1、D2）；由 `evals/e6/b1a.py` 生成的清单使用 |

E3 三组：长路由（现行 `skills/editing-skill-library/SKILL.md`，要求通读路由与注册表）；硬规则 + 检索（本目录 `entry-ungated/`）；硬规则 + 检索 + 门控（`skills-v2/editing-skill-library/`）。后两组以 `drilldown` 档运行 MCP 服务，检索用 `guide_search`。差别只限门控段由 `tests/runtime/test_entry_v2.py` 检查。
