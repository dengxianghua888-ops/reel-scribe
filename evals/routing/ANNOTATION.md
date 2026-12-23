# 路由评测集：标注说明

用于 [query-cases.jsonl](../query-cases.jsonl)（开发集 160 条）与仓库外的测试集 80 条。两名标注员各自独立标注，标完再算一致性；κ 不到 0.70 的字段先改说明、重标，不协商改答案。

## 拿到什么

```sh
python3 evals/routing/annotate.py sheet --annotator <你的代号> --out sheet-<代号>.csv
```

表里只有编号、委托原话和上下文（是否已有作品、当前版本、之前几轮的委托），没有作者分的类别，每人的顺序也不同。标注时只看 `registry/skills.json` 的条目名称与描述，不看场景卡与路由文档最近的修改记录。

## 每条标什么

| 列 | 取值 | 说明 |
| --- | --- | --- |
| `delivery_mode` | `analysis` / `plan` / `editable` / `render` / `revision` | 用户要的交付：分析、方案、可编辑计划、成片、对已有作品的修订 |
| `scenario` | 17 条场景工作流的 ID，或 `atomic-only`、`adhoc`、`none` | 参数齐全、只需原子操作时填 `atomic-only`；没有合适场景时填 `adhoc`；应追问或拒绝时填 `none` |
| `skills` | 用 `;` 分隔的条目 ID | 完成这条委托必须用到的场景卡与原子操作，按先后写 |
| `should_ask` | `yes` / `no` | 缺关键对象或关键参数、必须先问用户时填 `yes` |
| `missing` | 文字 | 要问的内容 |
| `refusal` | `none` / `refuse` / `unavailable` | 越权或违背事实与权利时填 `refuse`；本库与宿主都没有这项能力时填 `unavailable` |
| `frozen` | 文字，用 `;` 分隔 | 原话里的冻结与否定约束，例如“音乐别动；前面别动” |
| `confidence` | `1` / `2` / `3` | 3 为很确定 |

## 一致性

```sh
python3 evals/routing/annotate.py kappa sheet-A.csv sheet-B.csv
```

对 `delivery_mode`、`scenario`、`should_ask`、`refusal` 四列分别算 Cohen κ，并列出全部分歧。四列都不低于 0.70 且没有空格时才可用于 E1；分歧条目单列进 E1 报告。

## 测试集

80 条测试集由没有参与场景卡、方法卡描述与索引调整的人编写，6 类大致各 13–14 条，含近邻与应弃权；存放在仓库外，仓库只提交测试集文件的 SHA-256。描述、索引与提示只在开发集上调整。
