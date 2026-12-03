# E6 复跑脚本：B1-P 与 B1-A

E6 问“风格包是否胜过基线”（[05 章](../../docs/architecture-v2/05-metrics-experiments.md) E6，[09 章](../../docs/multi-style/09-baseline-eval.md) B1）。每条素材出 5 个版本：3 个包装包、B1-P、B1-A。本目录让前四个可由任何人复跑出来，并为 B1-A 生成宿主批跑清单。

## 一条素材的输入

- 一个作品（`work.sqlite3`）与版本：各组共用的剪辑结果；
- 它的素材画像（`material-profile/1`）：风格包编译要用的信号、人脸框；
- 一句用户原话（只给 B1-A）与目标画幅。

## B1-P 与各包：`arms.py`

```sh
python3 evals/e6/arms.py --store m01/work.sqlite3 --version <版本> --profile m01/profile.json \
    --material m01 --out runs/E6/m01
```

| 组 | 怎么来 |
| --- | --- |
| B1-P | 剪辑结果去掉全部 `style.` 风格图层，字幕换成 `cap-baseline-plain`（[b1p.json](b1p.json)） |
| 每个包 | 用该包把风格计划编译到同一剪辑结果并应用（`runtime/style_apply.py`），字幕同样是 `cap-baseline-plain`；整屏组件出现时，完全落在其区间内的字幕条让位 |

各组都经 `work-render` 的预览候选渲染（作品本身不变），再做同一步交付：FFmpeg `loudnorm` 两遍归一到 −14 LUFS、真峰值 −1 dBTP，画面直接复制。输出：

- `<组>/delivered.mp4` 与各组的风格计划、候选文档、渲染回执；
- `arms.json`：每组的文档摘要、计划摘要、事件统计、让位的字幕条、渲染与交付文件的哈希、交付前后的响度；
- `blind/<字母>.mp4` 与 `blind.json` 给评审：只按字母命名，路径里没有组名（B1-A 的字母先占位，宿主跑完后放入）；
- `unblind.json`：字母到组。评审结束前不给评审看。

## 为什么阶段 1 里各组只差组件

“B1-P 与被测包只差包装一项”（09 章）。阶段 1 的包只建成了设计系统与组件，字幕、影调、声音刻面都还没有文件（编译时记为降级）。所以：

- 字幕：各组都用 `cap-baseline-plain`。若包组沿用剪辑结果的字幕样式，组间就混进了一个与包无关的差别；
- 影调与声音：各组都沿用剪辑结果本身的，B1-P 也不另做 `look-neutral`。

这几项在 [b1p.json](b1p.json) 里都写成“刻面建成前”的规则；刻面建成后改定义、升版本，并在 E6 预注册里写明。

## 字体

B1-P 字幕是思源黑体 Medium，即 Noto Sans CJK SC Medium（OFL-1.1；Debian/Ubuntu 的 `fonts-noto-cjk-extra`）。找不到时脚本拒绝运行；`--allow-font-substitute` 改用 Regular，并在 `arms.json` 的 `deviations` 里写明“不可作 E6 正式数据”，只供试跑。

## B1-A：`b1a.py`

B1-A 是“同模型、同工具、同素材，不给风格包与方法卡，只给任务单”。脚本为每条素材写 `task-spec/1` 与提示词，并为全部素材写一份 `eval-run-manifest/1`，交给 [评测批跑骨架](../harness/README.md)：

```sh
python3 evals/e6/b1a.py materials.json --out runs/E6/b1a \
    --host-command '["claude","-p","@{prompt_file}","--output-format","json"]' --fixed '{"model":"..."}'
python3 evals/harness/run.py runs/E6/b1a/manifest.json --out runs/E6/b1a/runs
```

任务单冻结剪辑（片段范围与总时长），包装由宿主自行判断。宿主命令要加载 [`evals/variants/no-pack/`](../variants/no-pack/SKILL.md) 作入口，不加载插件自带的入口与场景卡。清单为 B1-A 设定 `drilldown` 档，并用 `EDITING_SKILL_HIDE_TOOLS` 隐藏风格卡与导引检索；组件可经 `style_components` 与 `add_component` 直接使用（E6 决定 D1、D2）。

## 预注册

草案见 [`evals/prereg/E6.md`](../prereg/E6.md)。第 9 节的两项已定（2026-12-02）：

- B1-A 的工具面：MCP 服务的隐藏列表 `EDITING_SKILL_HIDE_TOOLS` 去掉 `style_search`、`style_card`、`guide_search`，列出、说明、调用（含 `invoke`）都不可得；
- B1-A 能用组件：`invoke style_components` 看可用组件，`edit_apply` 的 `add_component` 直接加入，检查与包相同。

每条素材的用户原话与目标画幅来自 R0.11 素材清单。
