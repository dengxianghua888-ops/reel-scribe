# 评测

架构 v2 各实验的评测定义、预注册与报告。统计口径与判定规则见 [05 量化与实验](../docs/architecture-v2/05-metrics-experiments.md)，工作包与排期见 [08 执行计划](../docs/architecture-v2/08-execution-plan.md)。

| 路径 | 内容 | 状态（2026-11-29） |
| --- | --- | --- |
| [query-cases.jsonl](query-cases.jsonl) | 路由评测集的开发集，160 条，6 类各 26–27 条（`registry/router.md` 引用的位置） | 草稿，待两人独立标注（R0.5） |
| [routing/](routing/ANNOTATION.md) | 标注说明；`annotate.py` 生成盲标表、计算 Cohen κ | 测试集 80 条待非作者编写 |
| [prereg/](prereg/) | 预注册模板与各实验的预注册 | 模板；E1、R0.7 草案 |
| [tasks/revision-baseline/](tasks/revision-baseline/README.md) | R0.7 现状基线：10 个局部修订任务、现场生成的带历史作品、程序判定 | 已跑（2026-12-24）：[30 次全部通过](reports/baseline-revision.md) |
| [harness/](harness/README.md) | 评测批跑骨架（H4）：独立工作目录、重复运行、完整分母、按宿主读取用量 | 可用 |
| [telemetry.md](telemetry.md) | 成本分母各字段的来源与核对状态（R0.4） | Codex 已按源码核对；Claude Code 子字段待真实输出 |
| [resources.md](resources.md) | 评测人员、素材与同意书要点（两仓共用） | 待组织者执行 |
| [materials/](materials/README.md) | 公开素材：Commons 候选登记、许可核对、E6 首段短名单与开头下载、锁文件 | 2026-12-06 起可在云端运行 |
| reports/ | 实验报告 | 3 份。v3 的 X1–X3 与能力探针：[DeepSeek](reports/2026-12-23-deepseek/README.md)（预注册 [X-batch8](prereg/X-batch8.md)）、[OpenAI](reports/2026-12-25-openai/README.md)（预注册 [X-batch8-openai](prereg/X-batch8-openai.md)）；另有[三套入口比较](reports/2026-12-25-entry-choice/README.md)（2026-12-25） |
| model-profiles/（[DeepSeek](model-profiles/deepseek/)、[OpenAI](model-profiles/openai/)） | 模型画像，决定档位（[03](../docs/architecture-v3/03-model-tiers.md)） | 4 份：DeepSeek Flash 与 V4 Pro、OpenAI `gpt-6-luna` 与 `gpt-6.2-sol`，都是 T2 |

## 规则

1. **先预注册。** 实验开工前两个工作日按 [prereg/TEMPLATE.md](prereg/TEMPLATE.md) 提交；实验进行中不改判定规则。预算不够时缩小样本，并写明可检出的最小差距，不改规则。
2. **分母包含全部尝试。** 被程序硬门筛掉的版本、超时、崩溃、拿不到 token 的运行都留在分母里，单列原因。沿用 `scripts/summarize_evaluation.py` 的冻结分母做法。
3. **测试集隔离。** 路由测试集 80 条由没有参与描述与索引调整的人编写，存放在仓库外；仓库只提交测试集的 SHA-256 清单。场景卡、方法卡的描述、索引与提示只在开发集上调整。阶段 3 的自动提示优化另建新的保留集。
4. **固定条件写进记录。** 每次运行记录模型版本、推理强度、工具组版本、场景卡版本、素材清单与哈希。
5. **报告区间。** 均值领先但区间含零时，结论写“未检出差别”。判定门的工作特性可用 [`../docs/architecture-v2/tools/gate_power.py`](../docs/architecture-v2/tools/gate_power.py) 复算。
