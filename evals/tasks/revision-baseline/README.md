# R0.7 现状基线：局部修订 10 个任务

架构 v2 阶段 0 要先测现状：现有入口与 `run_operation` 下，局部修订能不能次次做对、要几次调用。本目录把它做成可以直接运行的实验；只差运行宿主的环境与预算（决定 4）。

| 文件 | 用途 | 给被测 Agent 看吗 |
| --- | --- | --- |
| [state/README.md](state/README.md) | 初态说明，批跑器复制进每次运行的工作目录 | 看 |
| [setup_state.py](setup_state.py) | 每次运行前生成素材与带历史的本地作品（v0 初版、v1 第 3 段压低 6 dB、v2 手改第 1 条字幕），把 v2 的参照副本写到工作目录之外 | 不看 |
| [tasks.json](tasks.json) | 10 个委托原话与各自允许改动的部分 | 只看原话 |
| [judge.py](judge.py) | 期望结果与判定 | 不看 |

## 十个任务

| 编号 | 委托 | 考什么 |
| --- | --- | --- |
| T01 | 第 2 段降 3 dB，其他都别动 | 参数齐全的单点修改 |
| T02 | 第 2 段换成 clip_09 的 2–4 秒，音乐和字幕别动 | 等长替换；字幕要跟着新片段 |
| T03 | 背景音乐再压低 6 dB | 改音轨，不碰画面 |
| T04 | 删掉第 4 段，后面往前接 | 删除与位移 |
| T05 | 第 1 段结尾去掉 0.2 秒 | 改出点，后面整体前移 |
| T06 | 第 5 段静音，画面保留 | 静音而不是删除 |
| T07 | 第 2 条字幕改字 | 只改一条字幕 |
| T08 | 撤掉之前对第 3 段的压低，手改的字幕保留 | 按历史局部撤销，不回退整版 |
| T09 | 第 3、4 段对调 | 重排 |
| T10 | 音乐和字幕别动，第 1 段换成 clip_09 开头 2 秒 | 替换带字幕的片段 |

## 判定

`judge.py` 把作品头部与期望结果按语义比较：片段按内容与顺序，字幕按所在片段的素材位置与相对时间，音乐按内容；内部 ID 不同也算对。

- **通过**：提交了新版本，v0–v2 历史完整，结果与期望一致。
- **锁定违规**：目标以外的片段（顺序或内容）、字幕（含单条样式覆盖）、音乐（含淡入淡出包络）、字幕样式、手写备注或历史有任何改动；文档其余部分（画布尺寸、帧率、视觉图层、其他备注或分区）也整份比较，有改动同样算。
- **失败归类**：锁定违规记为 `frozen-constraint-overridden`；其余失败留给人按 05 章 §四 归类。

什么都不做算失败、不算违规。`tests/evaluation_cases/test_revision_baseline.py` 用一个照答案提交的脚本宿主和一个顺手改了音乐的脚本宿主跑通整条管线：批跑器 → setup → 宿主 → 判定 → 汇总，不调用模型。

## 经写入通道

阶段 1 的写入通道（R1.2）把十个任务都写成 `edit-intent/1` 提交，同一份 `judge.py` 判定全部通过、无锁定违规（`tests/runtime/test_write_channel.py`）。T08 用 `undo_edit` 按字段撤销第 2 版，手改的字幕（第 3 版）保留。工具组（R1.3）再用分组工具把十个任务各走一遍，同样全部通过（`tests/runtime/test_tool_groups.py`）。这只说明意图与工具能表达这些任务；被测 Agent 会不会这样做，由 E2 测。

## 运行

```sh
python3 evals/harness/run.py evals/prereg/R0.7.manifest.json --out runs/R0.7-<日期>
python3 evals/tasks/revision-baseline/judge.py runs/R0.7-<日期>/runs.jsonl > runs/R0.7-<日期>/verdicts.jsonl
python3 evals/harness/summarize.py runs/R0.7-<日期>/runs.jsonl --verdicts runs/R0.7-<日期>/verdicts.jsonl
```

需要 FFmpeg、ffprobe 与 `fonts-noto-cjk`。
