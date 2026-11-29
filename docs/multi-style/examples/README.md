# 样例说明

除 `fingerprint.showcase.json` 为实测输出外，全部为 `authored-unvalidated` 的结构样例，数值与摘要为示意（`demo-*`），没有对应的真实素材、渲染或评审。用途是让 Schema、继承规则与相似度规则可以被程序检查。

2026-11-29 新增的四份交换文件样例（架构 v2.1 工作包 R0.8）中，`post-handoff.registration-desk.json` 与 `preference-event.take-selection.json` 取自精品短剧仓库首次付费试拍的真实记录：候选编号、`submit_id`、文件哈希与复核区间来自 `付费验证/登记桌15秒/deliveries/逐候选账本.json`，时间线与按用途取段的理由来自 `空间修订-剪辑单.json`，对白时码来自其 `cue_review`；可用区间按 24 fps 由秒换算成帧。原片在该仓库的发布归档中，路径按归档布局书写。`shot-request` 与 `generation-return` 两份是围绕试拍遗留问题（谁说“验”）写的示意，作品版本、任务编号与哈希为示例值。

| 文件 | 对象 |
|---|---|
| [material-profile.phone-review.json](material-profile.phone-review.json) | 8 分钟手机测评口播的素材画像（摘录） |
| [design-system.tech-redblack.json](design-system.tech-redblack.json) | 原创设计系统：技术看板·黑底红行 |
| [design-system.paper-highlighter.json](design-system.paper-highlighter.json) | 原创设计系统：纸感荧光·暖白纸底 |
| [component.spec-table.json](component.spec-table.json) | 组件：规格表（逐行点亮），含局部修改验收例 |
| [component.quote-giant.json](component.quote-giant.json) | 组件：巨幅引语 |
| [pack.speech-packaging-base.json](pack.speech-packaging-base.json) | 基础包：共用口播包装流水线（不可直接选用） |
| [pack.speech-spec-redline.json](pack.speech-spec-redline.json) | 皮肤包：红黑参数看板 |
| [pack.speech-bold-statement.json](pack.speech-bold-statement.json) | 皮肤包：观点大字 |
| [pack.speech-notebook-companion.json](pack.speech-notebook-companion.json) | 皮肤包：陪伴手记 |
| [pack.speech-editorial-magazine.json](pack.speech-editorial-magazine.json) | 机制包：黑白杂志专访（依赖主体遮罩） |
| [style-route-result.phone-review.json](style-route-result.phone-review.json) | 路由结果：稳妥 / 特色 / 反差三个方向 |
| [style-plan.phone-review.spec-redline.json](style-plan.phone-review.spec-redline.json) | 风格计划摘录：两个规格表实例与一个因间隔被丢弃的事件 |
| [post-handoff.registration-desk.json](post-handoff.registration-desk.json) | **真实记录**：登记桌 15 秒空间修订版的交接：7 条入选候选、10 段时间线、固定混音、四句对白、保护项、生成内容声明 |
| [shot-request.registration-desk.json](shot-request.registration-desk.json) | 示意：为“验”字补一镜正脸发令，含完整作品绑定 |
| [generation-return.registration-desk.json](generation-return.registration-desk.json) | 示意：一条 `VERIFIED`、一条 `SUBMISSION_UNKNOWN`，演示合同状态透传 |
| [preference-event.take-selection.json](preference-event.take-selection.json) | **真实记录**：旧锔镜按用途取段（选 T757、T909，不选复核最佳 T812 的理由） |
| [fingerprint.showcase.json](fingerprint.showcase.json) | **实测**风格指纹：用 `tools/measure_fingerprint.py` 量本仓库 README 的演示片（19.6 秒、9 个镜头）。可测四轴区分不出风格包（`discrimination.verdict = low`），见 12 章 R2 |

检查：`python3 docs/multi-style/validate_examples.py`（需要 `jsonschema`）。它校验 Schema、皮肤包只覆写允许字段、皮肤包不新增必需能力、同基础包皮肤相似度 < 0.85。

包中引用的部分刻面（如 `cmp/value-callout`、`rhythm/tight-explainer`、`look/neutral-crisp`）尚未写样例文件，属于第一期待建清单。
