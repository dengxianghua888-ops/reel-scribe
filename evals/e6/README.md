# E6 复跑脚本：B1-P 与 B1-A

E6 问“风格包是否胜过基线”（[05 章](../../docs/architecture-v2/05-metrics-experiments.md) E6，[09 章](../../docs/multi-style/09-baseline-eval.md) B1）。每条素材出 5 个版本：3 个包装包、B1-P、B1-A。本目录让前四个可由任何人复跑出来，并为 B1-A 生成宿主批跑清单。

## 一条素材的输入

- 一个作品（`work.sqlite3`）与版本：各组共用的剪辑结果；
- 它的素材画像（`material-profile/1`）：风格包编译要用的信号、人脸框；
- 一句用户原话（只给 B1-A）与目标画幅。

## 素材准备：`prepare.py`

下列命令以公开素材为例。只要使用了自录素材，就按[自录指南](../materials/self-recording.md#五命令在存放媒体的机器上运行)把 `--lock` 换成仓库外的私有副本；缓存、`--out`、实验运行目录都用仓库外受限目录。执行生成的 `arms.sh` 前先设置 `export E6_RUNS="$HOME/eval-media/runs/E6"`。带自录条目的摘要即使去掉了路径和转写，也不要写入仓库或公开。调用宿主前另核对授权与数据去向。

R0.11 的首段（[锁文件](../materials/materials.lock.json)里的 E6 单元）先要变成上面三样输入。每一步都可中断重跑，在存放首段媒体的机器上运行（R0.16 的完整运行指令见 [R0.16.md](R0.16.md)）：

| 步骤 | 做什么 | 产出（`<out>/<素材>/`） |
| --- | --- | --- |
| `locks` | 为本地转写原子写模型锁（放进模型目录）与环境锁 | `asr-model.lock.json`、环境锁 |
| `transcribe` | `speech-transcribe-local`：faster-whisper，中文，词级时间；未经人听 | `asr/transcript.json` |
| `prompts`、`observe` | 内容观察的提示词；`observe` 经 `--host-command` 调宿主作答，校验通过才保存，也可手工放入答案。已有答案只在绑定的转写摘要与当前转写一致时跳过；转写重做后旧答案会重新询问并替换，`build` 遇到过期答案只让该素材失败（`OBSERVATIONS_STALE`） | `observe.prompt.md`、`observations.json` |
| `build` | 剪辑结果、作品库、信号、人脸、画像、风格路由与分配 | `state/`（首段副本与作品库）、`profile.json`、`route.json`、`prepared.json` |

```sh
python3 evals/e6/prepare.py transcribe --lock evals/materials/materials.lock.json --cache ~/eval-media --out ~/eval-media/e6 \
    --model-lock <模型目录>/asr-model.lock.json --environment-lock ~/eval-media/e6/asr-environment.lock.json
python3 evals/e6/prepare.py observe --lock evals/materials/materials.lock.json --out ~/eval-media/e6 --host-command '["claude","-p"]'
python3 evals/e6/prepare.py build --lock evals/materials/materials.lock.json --cache ~/eval-media --out ~/eval-media/e6
```

`build` 的规则：

- **剪辑结果**：一个片段，从第一个词前 0.25 秒到“留够 30 秒的最后一个完整句”后 0.35 秒，取整帧。首段按固定时长截取，结尾常在半句里，所以不取最后一个词。字幕按句末标点、逗号、0.4 秒以上的停顿切条，太长的再按词平分：横屏每条不超过 16 字，竖屏 12 字，条间至少隔 2 帧，停留不到 5/6 秒的并入相邻分句重切；去掉两端标点、句内逗号换空格。这几个数取自发布技术门：各组共用这份字幕，它自己过不了，就没有包能过（2026-12-25 前按 18 字切、首尾相接，模拟口播 600 段没有一段能过）；样式就是 B1-P 的 `cap-baseline-plain`，B1-A 从与 B1-P 相同的起点开始。
- **信号**：数值与规格对由规则抽取（`runtime/content_signals.py`）；主张、转折、引语、限制、强调词等是模型观察（`content-observations/1`，带模型身份与置信度，只作候选）。没有答案时只有规则信号：依赖模型观察的指标（论证占比等）不写而不是记 0，需要主张的观点大字随之不合格。
- **人脸**：每秒一帧，取最大的正脸（OpenCV Haar 级联，`runtime/subject_zones.py`）；按头肩宽（脸宽的 3 倍）看左右哪侧空出三成画面；正脸出现在不到一半的帧里时不判断空侧。检测框不是真值，遮挡仍要看成片。
- **分配**：`style-route` 对全部包求资格与适配分；资格为 `eligible` 或 `eligible-degraded` 且适配分不低于 0.35 的包分到这条素材（预注册第 3 节）。
- **字幕技术门**：对共用字幕运行发布技术门的字幕与排版检查（`caption_checks`），不需要渲染。各组都用这份字幕，所以这里没过的，每一版都过不了。
- **汇总**：`<out>/prepared.json`（每条素材的信号数、人脸、派生指标、各包结论，以及每个包分到几条素材）、`<out>/materials.json`（给 `b1a.py`）、`<out>/arms.sh`（每条素材一行 `arms.py`，只带分到的包）。这几份带本机路径；`--summary-out evals/e6/prepared.summary.json` 另写一份不含路径与转写文本的摘要，可以提交。
- 正式运行加 `--reviewed-only`：只用人物层面核对为 ok 的单元。

所有素材用同一句用户原话（`BRIEF`）与同一目标（`GOAL = explain`），画幅按素材本身：首段没有真实的用户请求，逐条编写的措辞会在素材之间引入实验不测的差别。

## B1-P 与各包：`arms.py`

```sh
python3 evals/e6/arms.py --store m01/work.sqlite3 --version <版本> --profile m01/profile.json \
    --material m01 --out runs/E6/m01
```

| 组 | 怎么来 |
| --- | --- |
| B1-P | 剪辑结果去掉全部 `style.` 风格图层，字幕换成 `cap-baseline-plain`（[b1p.json](b1p.json)） |
| 每个包 | 用该包把风格计划编译到同一剪辑结果并应用（`runtime/style_apply.py`），字幕同样是 `cap-baseline-plain`；整屏组件出现时，字幕条在其区间内的部分让位：整条落在区间内的去掉，部分重叠的裁掉重叠部分（区间在条中间时分成两段），短到读不完的残段也去掉（不足 5/6 秒，或每秒超过 9 字） |

各组都经 `work-render` 的预览候选渲染（作品本身不变），再做同一步交付：FFmpeg `loudnorm` 两遍归一到 −14 LUFS、真峰值 −1 dBTP，画面直接复制。输出：

- `<组>/delivered.mp4` 与各组的风格计划、候选文档、渲染回执；
- `arms.json`：每组的文档摘要、计划摘要、事件统计、整条让位的字幕条（`suppressed_captions`）与被裁切的字幕条及其分段（`clipped_captions`）、渲染与交付文件的哈希、交付前后的响度、剪辑是否与共用的一致（`same_cut`）、交付文件过发布技术门的结果（`release_checks`：B0 与中文排版；合规门要交接文件，这里不跑）；
- `blind/<字母>.mp4` 与 `blind.json` 给评审：只按字母命名，路径里没有组名。B1-A 与其他组一起抽字母，`blind.json` 里每个字母都只是一个路径；B1-A 的字母只写在 `arms.json`（`b1a_letter`）与 `unblind.json` 里，组织者把宿主交付的文件复制成 `blind/<该字母>.mp4` 后再把 `blind/` 交给评审；
- `unblind.json`：字母到组。评审结束前不给评审看。

## 为什么阶段 1 里各组只差组件

“B1-P 与被测包只差包装一项”（09 章）。阶段 1 的包只建成了设计系统与组件，字幕、影调、声音刻面都还没有文件（编译时记为降级）。所以：

- 字幕：各组都用 `cap-baseline-plain`。若包组沿用剪辑结果的字幕样式，组间就混进了一个与包无关的差别；
- 影调与声音：各组都沿用剪辑结果本身的，B1-P 也不另做 `look-neutral`。

这几项在 [b1p.json](b1p.json) 里都写成“刻面建成前”的规则；刻面建成后改定义、升版本，并在 E6 预注册里写明。

## 字体

B1-P 字幕是思源黑体 Medium，即 Noto Sans CJK SC Medium（OFL-1.1；Debian/Ubuntu 的 `fonts-noto-cjk-extra`）。定义里的路径之外，脚本也在 macOS 的用户与系统字体目录、Homebrew 字体目录里按文件名找同一字面（`NotoSansCJK-Medium.ttc`、`NotoSansCJKsc-Medium.otf`）。找不到时脚本拒绝运行；`--allow-font-substitute` 改用 Regular，并在 `arms.json` 的 `deviations` 里写明“不可作 E6 正式数据”，只供试跑。

## B1-A：`b1a.py`

B1-A 是“同模型、同工具、同素材，不给风格包与方法卡，只给任务单”。脚本为每条素材写 `task-spec/1` 与提示词，并为全部素材写一份 `eval-run-manifest/1`，交给 [评测批跑骨架](../harness/README.md)：

```sh
python3 evals/e6/b1a.py materials.json --out runs/E6/b1a \
    --host-command '["claude","-p","@{prompt_file}","--output-format","json"]' --fixed '{"model":"..."}'
python3 evals/harness/run.py runs/E6/b1a/manifest.json --out runs/E6/b1a/runs
```

任务单冻结剪辑（片段范围与总时长），包装由宿主自行判断。宿主命令要加载 [`evals/variants/no-pack/`](../variants/no-pack/SKILL.md) 作入口，不加载插件自带的入口与场景卡。清单为 B1-A 设定 `drilldown` 档，并用 `EDITING_SKILL_HIDE_TOOLS` 隐藏风格卡与导引检索；组件可经 `style_components` 与 `add_component` 直接使用（E6 决定 D1、D2）。

每次运行前清单里的 `host.setup`（`b1a.py setup`）在运行目录里重建作品：批跑器复制的初态里，作品仍按准备目录的绝对路径指向素材，分组工具会以 `PATH_OUTSIDE_WORKSPACE` 拒绝；setup 把这些路径改指运行目录里的副本（字节须一致），用同一作品编号重新建库，把提示词里的版本换成新版本，并把准备时的版本与新版本写到 `<run_dir>/work-binding.json`。

## 盲评：`viewing.py`

给每位观众出一个网页，收回答案，格式直接给 `decide.py` 用：

```sh
python3 evals/e6/viewing.py make --prepared ~/eval-media/e6/prepared.json --runs ~/eval-media/runs/E6 \
    --questions ~/eval-media/e6/questions.json --viewers ~/eval-media/e6/viewers.json --out ~/eval-media/e6/viewing-1
python3 evals/e6/viewing.py collect --plan ~/eval-media/e6/viewing-1/plan.json --answers ~/eval-media/e6/answers.jsonl v01.json v02.json
```

- **事先准备：** `viewers.json` 写匿名编号、同意书编号、参与制作过因而要回避的素材；`questions.json` 写每条素材两道内容题（选择题，只问口播说了什么）。格式见脚本开头。每条素材的 `blind/` 里要有全部版本，B1-A 那版由组织者放进去。
- **发给观众：** 只发 `<out>/share`。里面是每人一个网页（`v01.html`）和共用的 `media/`，文件名不透露组别和素材。可以放共享盘、移动硬盘，或任何静态网站；手机上要用网站。`plan.json` 含对应关系和正确答案，留在组织者手里。
- **观众怎么做：** 每组两版先后看完（第一遍不能快进），答哪一版更好、各自能不能直接发布；第一次遇到某条素材时，看完第一版先答两道内容题。进度存在浏览器里，可以中途停；结束时把网页保存的 `v01.json` 发回。
- **分配：** 每组对比 5 人；尽量不让同一个人重复看同一条素材，重复的排到最后；左右顺序随机，并且对半。18 人、三个包、第一段 24 条时，每人约 40 组。
- **补人、补素材：** 先 `collect`，再带上 `--answers` 重新 `make`（换一个 `--out`）。它只问还缺的部分：有人退出时补给别人，`decide.py` 说 `more-materials` 时补素材，已有结论的包不再问。观众要求删除记录时，从 `answers.jsonl` 去掉这个编号的行，再这样补。
- **不浪费观众时间：** 第 1 条技术门已经不过的包，不会出现在网页里。

## 判定：`decide.py`

评审答完后，按预注册第 5 节逐包下结论，揭盲也在这一步：

```sh
python3 evals/e6/decide.py --prepared ~/eval-media/e6/prepared.json --runs ~/eval-media/runs/E6 --answers ~/eval-media/e6/answers.jsonl
python3 evals/e6/decide.py --power   # 不需要数据：某种水平的包有多大机会放行
```

`answers.jsonl` 每行是一位观众对一组对比的回答，只写字母，格式见脚本开头；它留在仓库外。内容问题每位观众对一条素材只答一次，答的是先看的那一版：各版说的是同一段话，看第二版时考的是记忆。答案不全、同一人重复作答、试跑用的替代字体、素材用了不同版本的 B1-P 定义，都会停止判定并说明原因。

| 结论 | 含义 |
| --- | --- |
| `more-materials` | 还没有定论，`why` 写明总共要多少条 |
| `not-released` | 规则 1–3 有一条没过 |
| `not-on-the-shelf` | 胜过 B1-P，但没有证明不输给 B1-A |
| `limited-trial` | 可上货架 |
| `default` | 对 B1-A 也胜出，作默认推荐 |

## 预注册

草案见 [`evals/prereg/E6.md`](../prereg/E6.md)。第 9 节的两项已定（2026-12-02）：

- B1-A 的工具面：MCP 服务的隐藏列表 `EDITING_SKILL_HIDE_TOOLS` 去掉 `style_search`、`style_card`、`guide_search`，列出、说明、调用（含 `invoke`）都不可得；
- B1-A 能用组件：`invoke style_components` 看可用组件，`edit_apply` 的 `add_component` 直接加入，检查与包相同。

用户原话与目标画幅由 `prepare.py` 写进 `materials.json`：原话各条相同（见上文“素材准备”），画幅按素材。
