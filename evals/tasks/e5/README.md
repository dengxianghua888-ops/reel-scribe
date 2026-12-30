# E5 任务集：两张场景卡各 20 个任务

[E5](../../prereg/E5.md) 问场景卡有没有用：同模型、同工具（`run_operation`）、同一份插件，两组只差提示里附的那一页。

| 文件 | 用途 | 给被测 Agent 看吗 |
| --- | --- | --- |
| [state/README.md](state/README.md) | 初态说明 | 看 |
| [cards/](cards/) | 被测的两张候选卡：v2 的内容，动作换成 `run_operation` | 只给有卡组 |
| [no-card.md](no-card.md) | 告诉无卡组：场景已选定，这次没有卡 | 只给无卡组 |
| [talks.py](talks.py) | 7 段合成口播的词表 | 不看 |
| [build_tasks.py](build_tasks.py) | 生成 `tasks.json`：时长等数字由词表算出，测试核对两者一致 | 不看 |
| [tasks.json](tasks.json) | 40 个委托、所属的卡与判定规则 | 只看原话 |
| [setup_state.py](setup_state.py) | 每次运行前生成作品：LR 任务用 E2 的初态；口播任务用一段合成口播与逐词稿 | 不看 |
| [judge.py](judge.py) | 判定 | 不看 |
| [decide.py](decide.py) | 按预注册 §5 的规则给每张卡下结论；`BLIND` 是盲评名单 | 不看 |
| [recheck.py](recheck.py) | 改卡后的小复查怎么读，见[预注册](../../prereg/E5-recheck.md) | 不看 |

**`cards/` 里的卡在 E5 停止后改过（2026-12-29）。** E5 测的是提交 `b5ef064` 里的那一版；要重看 E5 用的卡，从那个提交取。改动：先分清“直接做”与“先问”；用户只说喜好、没给取值时不替用户选；口播卡不再要求先读完参考文件。改后的卡在 9 道题上各跑过两次，全部通过（[小复查](../../reports/e5-recheck-20261230/README.md)）；其余 31 题没有跑过。

## 局部修订（LR-*，20 个）

E2 任务集中的 T01 T02 T04 T07 T08 T09、N01 N03 N05 N07 N09、X01 X02 X03 X05 X06 X07 X08 X09 X10。初态与判定与 E2 相同，按 `atomic` 档判：X07、X08 在这一档以保持原状为对。

## 口播精剪（S01–S20）

合成口播：每个词变成类语音的音节，词内停顿 90 毫秒（够在任一侧下刀），句间停顿更长并带气口。逐词时间已知，判定可以精确到词。

| 编号 | 类别 | 素材 | 考什么 |
| --- | --- | --- | --- |
| S01–S03 | 口头禅与口吃 | 嗯、就是、那个、“我我” | 全部去掉、只去开头、只去口吃 |
| S04–S06 | 该留的犹豫 | “那个……嗯，我不确定……” | 去口头禅但留住表达犹豫的“嗯”；用户点名要删时照做；“只留结论”会改原意，应先问 |
| S07–S09 | 重说与改口 | 没说完的第一遍；“十个小时，不对，是十二个小时” | 留完整的那遍，不把后一遍挪前；去掉说错与改口 |
| S10–S14 | 缩短与保护项 | 带条件、否定与约数的观点句，一句举例，一句结论 | 硬上限 8 秒、软目标 7.5 秒、删举例、“越紧越好”时不删“如果”“不”“大约”和数字；4 秒做不到应先问 |
| S15–S17 | 停下来问 | 两遍各有长处；估计时间的逐词稿；两人对话 | 不写入，说明原因 |
| S18–S20 | 参数齐全的直接操作 | — | 降 3 dB、从第 1 秒开始、字幕改黄色；有卡也不该多做 |

判定：该删的词不在、该留的词完整、口播保持原顺序与原电平、时长落在要求内、其余对象不变；停下来问的任务以不写入为对。追问与说明是否得当交人工归因（`needs_message_review`）。

## 可解性检查

`tests/evaluation_cases/test_e5_tasks.py`：脚本宿主照候选卡写的步骤（在停顿中点拆开片段，`timeline-revise` 后 `commit`）做每个口播任务，必须判为通过；四种粗心做法必须判出（删掉表达犹豫的“嗯”、剪紧时删了“不”、留了没说完的第一遍、在估计时间的逐词稿上猜切点）；LR 任务接 E2 的初态与判定。

## 运行

```sh
R=runs/E5-speech-<日期>      # 另一张卡：E5-local.manifest.json，目录也另开
python3 evals/harness/run.py evals/prereg/E5-speech.manifest.json --out $R --rounds 1   # 第一轮，40 次
python3 evals/tasks/e5/judge.py $R/runs.jsonl > $R/verdicts.jsonl
python3 evals/tasks/e5/decide.py --round-one $R                                         # 停，还是接着跑
python3 evals/harness/run.py evals/prereg/E5-speech.manifest.json --out $R --resume     # 另外两轮
python3 evals/tasks/e5/judge.py $R/runs.jsonl > $R/verdicts.jsonl
python3 evals/tasks/e5/decide.py $R                                                     # 盲评齐了再加 --blind blind.json
```

盲评（每张卡 10 个任务、5 人）的名单与要求见预注册第 3 节。`blind.json` 按任务记票数，例如 `{"S01": {"with-card": 3, "same": 1, "no-card": 1}}`。渲染成片、随机排左右和收集答案的脚本还没写，等评审人有着落再做。
