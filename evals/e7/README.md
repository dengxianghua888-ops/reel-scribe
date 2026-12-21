# E7 片段集：程序部分

[E7](../prereg/E7.md) 问模型评审与人工标签一致到什么程度。这里是不需要人的部分：注入已知缺陷、生成片段—问题清单、计算一致率。人工标签由两名标注员按 `labeler.csv` 作答，第三人仲裁分歧。

| 文件 | 做什么 |
| --- | --- |
| [inject.py](inject.py) | 在片段副本里注入已知缺陷并记录位置：字幕压脸、字幕出安全区、接点咔哒、组件遮脸、音画不同步（音频晚 200 毫秒，超过 ITU-R BT.1359 的 185 毫秒上限）、字幕错字 |
| [build_items.py](build_items.py) | 按预注册的 80 / 80 / 40 生成 200 项：E6 的“包对 B1-P”成对比较（模型左右各问一次）、能否交付（一半干净、一半注入，六类缺陷尽量均分；字幕压脸、组件遮脸只配检出人脸框的片段，这类片段不够时其余的改成用得最少的其他缺陷，`summary.json` 的 `shortfalls.face_defects` 写明）、内容题（人写题目与答案） |
| [clips.py](clips.py) | 从素材锁文件的首段里切干净短片（默认每条素材 2 段 × 12 秒），用 OpenCV 正脸检测给每段一个人脸框（几帧取中位数，扩到头肩）；框记为 `detected-haar`，标注表里给人确认；没检出人脸的列出来，不会被分到两类压脸缺陷；已切好的片段只在源文件哈希、时间窗与编码参数都相同时复用（记在旁边的 `<片段>.cut.json`），否则重切 |
| [score.py](score.py) | Cohen κ（片段层 bootstrap 区间）、人与人 κ、换位翻转率（Wilson 区间）、各类缺陷检出率，以及第 5 节的判定。证据不全时不放行初筛：任一项缺人工参照（两名标注员有人没答、内容题答案不全，或分歧未仲裁）、模型漏答或答案无效、同一问重复作答，`decision.complete_evidence` 都为假，`prescreen_allowed` 随之为假；缺的编号列在 `unresolved_items`、`missing_or_invalid_model_asks`、`duplicate_model_asks`。两名标注员在 A/B 或能否交付上的 κ 低于 0.6 时（第 5 节规则 4），`decision.labels_reliable` 为假，同样不放行。某类答案只有一个类别时（例如都选包、都答能交付），κ 无定义，记为 `null`，不算一致，也不放行 |

清单只按编号命名片段，评审看不到组名；答案、注入记录与组别在 `key.json`，判定前不给标注员与模型。素材不够时如实报告缺口，不用重复片段凑数。

```sh
python3 evals/e7/build_items.py e7-config.json --out runs/E7-set     # e7-build/1 配置，见脚本说明
python3 evals/e7/score.py --items runs/E7-set/items.jsonl --key runs/E7-set/key.json \
    --labels l1.csv l2.csv --adjudicated adj.csv --model model-answers.jsonl
```

### 标注表 `labeler.csv`

列为 `item_id, category, files, question_id, question, choices, answer, note`。A/B 与能否交付每项一行，`question_id` 空着，`choices` 列出可填的答案。内容题每题一行，`question_id` 是题号，`choices` 用“ | ”隔开各选项，`answer` 照抄其中一个。标注员只填 `answer` 与 `note`，表交回后直接交给 `score.py --labels`；仲裁表同样格式，只留分歧项。内容题某一题没填或填的不是选项之一时，该项记为缺参照（`unresolved_items`），不记为答错。模型请求里的内容题附 `answer_format`：一个 JSON 对象，键为题号、值为照抄的选项。

字幕类缺陷要一种带中文字形的字体：依次找 `E7_CAPTION_FONT`、Noto Sans CJK（Linux 包或 Homebrew）、macOS 自带的冬青黑体、苹方、华文黑体，最后用 fontconfig 为简体中文选的字体；注入记录写明用了哪个字体文件。找不到时字幕类测试跳过，其余照常。

素材：成对比较来自 E6 的复跑结果（`evals/e6/arms.py`），干净片段与内容题素材来自公开语料（[evals/materials/](../materials/README.md)）。测试 `tests/evaluation_cases/test_e7_set.py`。

### E6 成对素材进入 E7 前单独核准

两道检查，缺一不可。第一道由程序做：配置的 `material_locks` 列出素材锁（公开锁；有自录时再加仓库外的私有锁），有 `e6_arms` 时必填。不在任何锁里的素材直接报 `E7_MATERIAL_UNKNOWN`；自录素材一律跳过并计入 `self_recorded_skipped`，因为录制同意书只覆盖 E6，审批清单上列了也不用。第二道由人做：评测组织者核对 E7 用途、接收方和素材授权后，在本地配置的 `approved_ab` 中为每个素材编号登记**实际交付文件**的 SHA-256（键为素材编号，值为获准用在 E7 的文件摘要数组）。不要从 `arms.json` 批量生成这份审批清单，不要把私有清单或授权记录提交仓库。摘要只用来确认文件没换，不能代替授权。

一对里两个版本都须在清单上，缺失则不打开媒体文件，记入数量缺口。已获准文件的实际内容与登记摘要不符则报错。每次用新的输出目录；失败的输出不得分发。此检查仅适用于 E6 成对素材；干净片段与内容题仍须由组织者核对公开语料来源。
