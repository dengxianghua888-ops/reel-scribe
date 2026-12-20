# E7 片段集：程序部分

[E7](../prereg/E7.md) 问模型评审与人工标签一致到什么程度。这里是不需要人的部分：注入已知缺陷、生成片段—问题清单、计算一致率。人工标签由两名标注员按 `labeler.csv` 作答，第三人仲裁分歧。

| 文件 | 做什么 |
| --- | --- |
| [inject.py](inject.py) | 在片段副本里注入已知缺陷并记录位置：字幕压脸、字幕出安全区、接点咔哒、组件遮脸、音画不同步（音频晚 200 毫秒，超过 ITU-R BT.1359 的 185 毫秒上限）、字幕错字 |
| [build_items.py](build_items.py) | 按预注册的 80 / 80 / 40 生成 200 项：E6 的“包对 B1-P”成对比较（模型左右各问一次）、能否交付（一半干净、一半注入，六类缺陷尽量均分；字幕压脸、组件遮脸只配检出人脸框的片段，这类片段不够时其余的改成用得最少的其他缺陷，`summary.json` 的 `shortfalls.face_defects` 写明）、内容题（人写题目与答案） |
| [clips.py](clips.py) | 从素材锁文件的首段里切干净短片（默认每条素材 2 段 × 12 秒），用 OpenCV 正脸检测给每段一个人脸框（几帧取中位数，扩到头肩）；框记为 `detected-haar`，标注表里给人确认；没检出人脸的列出来，不会被分到两类压脸缺陷 |
| [score.py](score.py) | Cohen κ（片段层 bootstrap 区间）、人与人 κ、换位翻转率（Wilson 区间）、各类缺陷检出率，以及第 5 节的判定。证据不全时不放行初筛：任一项缺人工参照（两名标注员有人没答、内容题答案不全，或分歧未仲裁）、模型漏答或答案无效、同一问重复作答，`decision.complete_evidence` 都为假，`prescreen_allowed` 随之为假；缺的编号列在 `unresolved_items`、`missing_or_invalid_model_asks`、`duplicate_model_asks`。两名标注员在 A/B 或能否交付上的 κ 低于 0.6 时（第 5 节规则 4），`decision.labels_reliable` 为假，同样不放行 |

清单只按编号命名片段，评审看不到组名；答案、注入记录与组别在 `key.json`，判定前不给标注员与模型。素材不够时如实报告缺口，不用重复片段凑数。

```sh
python3 evals/e7/build_items.py e7-config.json --out runs/E7-set     # e7-build/1 配置，见脚本说明
python3 evals/e7/score.py --items runs/E7-set/items.jsonl --key runs/E7-set/key.json \
    --labels l1.csv l2.csv --adjudicated adj.csv --model model-answers.jsonl
```

字幕类缺陷要一种带中文字形的字体：依次找 `E7_CAPTION_FONT`、Noto Sans CJK（Linux 包或 Homebrew）、macOS 自带的冬青黑体、苹方、华文黑体，最后用 fontconfig 为简体中文选的字体；注入记录写明用了哪个字体文件。找不到时字幕类测试跳过，其余照常。

素材：成对比较来自 E6 的复跑结果（`evals/e6/arms.py`），干净片段与内容题素材来自公开语料（[evals/materials/](../materials/README.md)）。测试 `tests/evaluation_cases/test_e7_set.py`。
