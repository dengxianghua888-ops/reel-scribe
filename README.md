<div align="center">

![影述 Reel Scribe：给 AI Agent 的视频剪辑技能库](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/banner.jpg)

### 让 AI Agent 像剪辑师一样剪视频

看懂素材 · 想好怎么讲 · 剪辑、字幕、声音、画面、调色一步步做出来 · 说一句话就能精准地改

[![GitHub stars](https://img.shields.io/github/stars/dengxianghua888-ops/reel-scribe?style=flat&color=ff9b52)](https://github.com/dengxianghua888-ops/reel-scribe/stargazers)
[![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](docs/local-setup.md)
[![MCP](https://img.shields.io/badge/MCP-stdio-6f42c1)](docs/local-setup.md)
[![M8ven Score](https://m8ven.ai/badge/mcp/dengxianghua888-ops-douyin-film-recap-vpiziq?v=cba82ac0fa1d95c3c8c2b6d37a6390ec)](https://m8ven.ai/mcp/dengxianghua888-ops-douyin-film-recap-vpiziq?s=readme)

**简体中文** · [English](README.en.md)

[能剪什么](#-能剪什么片子) · [效果展示](#-效果展示) · [能力一览](#-能力一览) · [快速开始](#-快速开始) · [影视解说](workflows/raven-film-recap/SKILL.md)

![能力全景：一句话需求，经过 17 条场景工作流、580 张讲法风格卡和 52 个剪辑操作，变成可以放心修改的作品](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/overview.jpg)

</div>

## ✨ 为什么是影述

**影述（Reel Scribe）** 是一套给 AI Agent 用的视频剪辑技能库。它把剪辑师的经验整理成 Agent 能直接执行的工作流、讲法和操作：剪口播、做影视解说、整理访谈、剪 Vlog、出多平台版本，一句话就能交给 Agent。

- 🎬 **懂剪辑，不只是套滤镜**
  - 17 条场景工作流，写的是剪辑判断本身：口播要保住观点和停顿，悬疑解说要守住揭示顺序，教程要让观众跟得上操作。
  - Agent 先理解素材、给出方案，再动手。
- 🎭 **同一份素材，能换很多种讲法**
  - 580 张风格卡覆盖 16 类内容，每张写清楚适合什么素材、怎么推进、什么不能做、怎么算做好。
  - 拿不准时，可以让 Agent 先给几个方向，再选一个往下做。
- 🗣️ **用说话的方式改片子**
  - “短一点”“暖一点”“这句字幕别动”“最后那个镜头别碰”，都会变成可复现的参数和明确的修改范围。
  - 改一处，不会动到你满意的部分；不满意，也可以只撤回那一步。
- ✅ **每一步都能核对**
  - 每次执行都会留下回执，作品渲染完还会读回成片，核对帧数和保护范围。
  - 每个版本都有记录，随时可以回到上一版。
- 🔌 **用你自己的 Agent 和工具**
  - Claude Code、Codex 等能读取本地文件的 Agent 都可以直接使用。
  - 剪辑工具可以接你已有的 MCP、CLI 或编辑器，也可以用库里自带的本地执行器（FFmpeg + Python）。

## 🎬 说一句话，Agent 就开始干活

![示例：用户的一句需求，以及 Agent 按工作流执行的六个步骤](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/workflow.jpg)

你描述想要的效果和不能动的地方，Agent 选择对应的场景工作流：先读素材、出方案，再逐步调用原子操作完成制作，最后读回成片核对。想先看方案再决定，也可以只停在分析这一步。

## 🧭 能剪什么片子

17 条工作流，按你想做的事分成四组。点名字可以看这条工作流的完整方法。

### 把话讲清楚

| 场景 | 你可以这样说 | Agent 会盯住什么 | 投入状态 |
|---|---|---|---|
| [口播剪辑](workflows/raven-speech-edit/SKILL.md) | “剪到三分钟，观点别丢” | 去掉口误和重复，保住观点、限定条件和自然停顿 | 阶段 1 主线 |
| [访谈与多机位](workflows/raven-interview-multicam/SKILL.md) | “三个机位对齐，谁说话切谁” | 问答关系、机位同步，还有听的人的反应镜头 | 暂停投入 |
| [课程与会议](workflows/raven-course-meeting/SKILL.md) | “两小时的课剪成十分钟精华” | 知识点的先后依赖，结论是谁说的 | 暂停投入 |
| [软件教程](workflows/raven-software-tutorial/SKILL.md) | “把录屏剪成新手能跟着做的教程” | 步骤完整、焦点清楚、操作有结果 | 暂停投入 |

### 把故事讲好

| 场景 | 你可以这样说 | Agent 会盯住什么 | 投入状态 |
|---|---|---|---|
| [影视解说](workflows/raven-film-recap/SKILL.md) | “做成悬疑感的解说，先别剧透结局” | 人物和因果、揭示顺序、名场面，旁白和原声怎么分工 | 独立维护 |
| [原创短剧、漫剧](workflows/raven-drama-production/SKILL.md) | “帮我写三集短剧，再拆成分镜” | 人物目标、跨场状态、分镜，以及局部返修 | 并入短剧技能 |
| [纪录叙事](workflows/raven-documentary-story/SKILL.md) | “用这些采访和资料讲清这件事” | 事实、原话和观点分开，每一条都有来源 | 暂停投入 |
| [Vlog、旅行](workflows/raven-vlog-journey/SKILL.md) | “把三天的素材剪成一条有感觉的短片” | 视角、路线和体验的变化，不做风景拼贴 | 暂停投入 |

### 把画面剪燃

| 场景 | 你可以这样说 | Agent 会盯住什么 | 投入状态 |
|---|---|---|---|
| [活动高光](workflows/raven-event-highlights/SKILL.md) | “从这场比赛里剪五个高光” | 铺垫、动作、结果都要在，不只看音量最大的地方 | 暂停投入 |
| [音乐混剪](workflows/raven-music-montage/SKILL.md) | “跟着这首歌剪，副歌要有爆发力” | 乐段结构、画面母题和情绪起伏 | 暂停投入 |
| [商品叙事](workflows/raven-commerce-story/SKILL.md) | “三十秒讲清楚这个杯子好在哪” | 先看见效果，卖点有依据，不夸大 | 下一阶段 |
| [图文成片](workflows/raven-script-generation/SKILL.md) | “把这篇文章和几张图做成短片” | 文稿怎么对应镜头，前后画面是否连贯 | 暂停投入 |

### 改好、发出去

| 场景 | 你可以这样说 | Agent 会盯住什么 | 投入状态 |
|---|---|---|---|
| [局部修改](workflows/raven-local-revision/SKILL.md) | “最后一句字幕改一下，其他别动” | 只改你点名的地方，你手工改过的也会保住 | 阶段 1 主线 |
| [节奏重构](workflows/raven-pacing-restructure/SKILL.md) | “中间有点拖，紧凑一点” | 哪里该快、哪里该留，不伤原话和因果 | 暂停投入 |
| [参考风格](workflows/raven-reference-style/SKILL.md) | “学这条片子的节奏，字幕不要学” | 拆开参考片的做法，只搬你选的那几样 | 暂停投入 |
| [多平台版本](workflows/raven-multiplatform-batch/SKILL.md) | “出一个竖屏版和一个方形版” | 每一版都要讲得完整，构图和字幕重新安排 | 暂停投入 |
| [多语言](workflows/raven-localization/SKILL.md) | “做一版英文字幕” | 意思忠实、术语统一、字幕来得及读完 | 暂停投入 |

> **“投入状态”说的是我们现在把力气花在哪里，不是哪条能用、哪条不能用，17 条都可以点名使用。**
> **阶段 1 主线**：正在准备真实素材评测；**下一阶段**：接着做；**独立维护**：有自己的完整工具；**并入短剧技能**：导演部分并到另一套短剧技能，这里保留执行部分；**暂停投入**：方法保留，暂时不更新。

## 🎨 效果展示

### 口播精剪

![示例：一段口播原话，划掉口头禅、说错的半句和过长的停顿，保留限定条件](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/speech.jpg)

删的是口头禅、说错重来的半句和过长的停顿；“只适合刚入门的人”这种限定条件会留下，因为删了意思就变了。剪点按逐词时间来定，入点和出点要先听过确认，避免把一个字切成两半。（图为示例文稿。）

打开分组工具后，还可以直接按字改：删掉第几个字到第几个字，或者把删掉的字找回来，画面、声音和字幕一起跟着走。

### 说了别动，就不会动

![一次真实修改：第二个镜头缩短、最后一句字幕更换，其余镜头不变](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/revision.jpg)

一次真实运行：只缩短第二个镜头、只换最后一句字幕。没点名的镜头和字幕都保持原样，画面逐帧对得上。修改保存成第 2 版，第 1 版还在，随时能退回去。

### 一条片子，多个画幅

![同一个镜头的横屏、竖屏、4:5 和方形版本](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/versions.jpg)

裁切位置由 Agent 看过画面后指定，主体留在画面里，而不是一律居中裁。每个版本可以单独改，也可以批量导出；中途失败的可以接着跑，已经做好的不会重做。

### 换一种讲法

同一段素材，讲法不同，成片就不同。以口播里的“紧凑观点”这张卡为例：

| 卡上写了什么 | 内容 |
|---|---|
| 什么时候用 | 观点明确、证据够，想压短，也允许调整结构 |
| 怎么推进 | 有限主张 → 证据 → 具体例子 → 边界 → 结论 |
| 不能做什么 | 只留结论和金句，把限制删掉，说得太绝对 |
| 怎么算做好 | 观众能复述主张和它的适用范围 |

像这样的卡一共 580 张，覆盖口播、访谈、解说、纪录、商品、混剪、Vlog、教程等 16 类，见 [styles/](styles/)。

### 换一套画面包装

![真实渲染：同一段素材上的三套包装，红黑参数看板、观点大字、陪伴手记，共六种图文组件](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/packs.jpg)

规格表、大字、批注这些图文，由组件直接渲染成透明图层叠在画面上。三套包装共用一套剪辑，只换外观；规格表只改第二行，别的组件不会重做。（草案阶段，只在源码仓库里试用；图中文字为示例。）

### 中文字幕

![烧录中文字幕的画面](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/captions.jpg)

字体、字号、颜色、边距和安全区都按参数执行，字体文件按哈希绑定。字幕时间可以来自转写、对齐或剧本。改字幕时只动指定的那一行。

### 调色、质感与 Log

![演示：中文字幕、一句话调色、胶片质感、相机 Log 还原、统一影调](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/showcase.webp)

▶ [观看高清演示视频](https://github.com/dengxianghua888-ops/reel-scribe/blob/main/docs/assets/readme/showcase.mp4) · 片中每个效果都由本库的原子操作生成

**一句话调色**

![调色前后对比：人物镜头](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/grade.jpg)

“更暖”“对比强一点”“颜色浓一点”这类说法，会按固定的映射表换成白平衡、曲线和饱和度参数，并逐项校验方向对不对。

- 调色层可以叠加，也可以单独撤回。
- 支持曝光、白平衡、ASC CDL、曲线、HSL、高光滚降和 LUT。
- 风格卡附带参数模板和上限，避免把画面调坏。

**胶片质感**

![胶片质感前后对比：焊接火花的光晕、颗粒和暗角](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/texture.jpg)

光晕只出现在高光处（看焊接火花周围的辉光），颗粒带随机种子、可以复现，暗角可以单独开关。三种效果都可以写进作品，和调色一起渲染。

**相机 Log 一键还原**

![S-Log3 原始画面与转换后的 Rec.709 对比](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/log.jpg)

灰蒙蒙的 Log 素材可以直接转成标准画面，支持 Apple Log、S-Log3、V-Log、ARRI LogC3/LogC4、Canon Log、D-Log 等相机曲线。

- 转换可以用固定版本的 OpenColorIO 配置，也可以用厂商官方 LUT。
- 用 ARRI 官方 LUT 转换 AMIRA 原片，结果与相机自己输出的 Rec.709 几乎一致（中位 ΔE2000 约 0.5）。
- 手机 HDR（HLG/PQ）也能转成 SDR。

**整片统一影调**

![逆光镜头套用同一调色层的前后对比](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/look.jpg)

同一个调色层可以套到整部作品的所有镜头上。还可以：

- 拿一张参考图，自动拟合出可编辑的调色参数；
- 检查肤色、天空等保护区域在镜头之间是否一致，不达标就不出片。

## 🧰 能力一览

![能力架构：入口、判断、动手、保护、核对五层，另有专门工具和正在打磨的能力](https://raw.githubusercontent.com/dengxianghua888-ops/reel-scribe/main/docs/assets/readme/architecture.jpg)

一条片子从上往下走五层：听懂你要什么，想好怎么剪，动手做，保护你满意的部分，最后核对做到了没有。标着“可选”的需要手动打开。

### 52 个剪辑操作

每个都可以单独调用，Agent 按需组合：

| 类别 | 项 | 能做什么 |
|---|---|---|
| 素材理解 | 7 | 看清素材规格、抽帧、扫描画面和声音变化、本地语音转写、导入转写稿、和参考稿比对、测多机位时间差 |
| 选段成计划 | 7 | 把选好的口播、教程步骤、多机位切点、课程内容、赛事回合和译配，变成可以直接执行的剪辑计划；还能把教程结果提到开头预览 |
| 时间线与画面 | 8 | 修剪和变速、局部修订、渲染、换画幅、录屏放大和高亮、画面叠层、图片做成运镜、统一图片颜色 |
| 字幕 | 3 | 字幕时间跟着剪辑走、按样式烧录、核对有没有漏字 |
| 声音 | 5 | 提取、混音、淡入淡出、macOS 系统语音配音、检查卡点准不准 |
| 调色与质感 | 9 | 色彩测量、一句话调色、参考图拟合、镜头一致性检查、LUT、HDR 与 Log 转换、胶片质感 |
| 作品与版本 | 5 | 版本记录与恢复、作品渲染、派生变体、批量导出、查看一处修改会影响哪些步骤 |
| 简报与风格 | 5 | 整理创作简报、推荐做法、迁移参考片、编译风格配方、2～4 种包装并排预览 |
| 交付核对 | 2 | 成片技术质检、教程结果是否真的做出来 |
| 生成衔接 | 1 | 给你选的生成模型记任务账，结果不明时不会自动重复提交 |

完整列表见 [atomic/](atomic/)，任务怎么分配见 [registry/router.md](registry/router.md)。

### 专门工具

- 🎞️ **[影视解说流水线](workflows/raven-film-recap/douyin-film-recap/README.md)**：可以单独安装的完整制作工具，从字幕和镜头一路做到分镜、配音、竖屏成片和质检报告。
- 🎭 **剧情工具**：检查人物状态和分镜前后是否对得上；改了一处，按声明的依赖列出受影响的场次。
- 🧩 **Blender 桥接**：把剪切导入 Blender、读回你手工改过的结果、调色参数互通。

### 可选与实验能力

都已经写好并有自动化测试，但还没有用真实作品评测过效果，所以默认不开：

| 能力 | 能做什么 | 怎么用 |
|---|---|---|
| 🧰 分组工具 | 把常用操作合成 15 个更好上手的工具：读作品、提议修改、确认写入、撤销一步、出预览 | 设置 `EDITING_SKILL_TOOL_EXPOSURE` |
| ✂️ 按字剪辑 | 删掉或找回某几个字；要保护的词不会被删，剪点太紧会拒绝并说明 | 随分组工具 |
| ✍️ 一次一个写者 | 先看会动到哪里，再写入；同一作品同一时间只让一方修改，重复提交不会写两次 | 随分组工具 |
| 🚦 发布前检查 | 画面声音规格、字幕读速与断行、中文标点、AI 生成标识和备案信息 | 随分组工具 |
| 🎨 画面包装 | 三套包装、六种图文组件，可以只改其中一个 | 源码仓库试用 |
| 🔎 素材画像 | 找出数字、金句、停顿和人脸位置，给包装和剪点做参考 | 源码仓库试用 |
| 🧪 智能编排 | 把一句话拆成任务单和步骤图，自动安排先后、断点续跑、逐步验收；模型能力不够时，换成更稳的做法并如实说明 | 源码仓库试用，见 [harness/](https://github.com/dengxianghua888-ops/reel-scribe/tree/main/harness) |

开关怎么设，见[本地接入说明](docs/local-setup.md)。

## 🔒 放心交给它

| 你担心的 | 影述怎么做 |
|---|---|
| 改一处，别处跟着变 | 先圈定修改范围，范围外出现变化就不提交 |
| 改坏了回不去 | 每次修改都是新版本，旧版本一直保留，也可以只撤回其中一步 |
| 原素材被改动 | 只读取源文件，结果写到新的位置 |
| 说做完了，其实没做到 | 每次执行留下回执，渲染后读回成片再核对 |
| 做不到却悄悄换做法 | 参数不支持、素材不符合要求时直接停下，说明原因 |
| 密钥和费用 | 读取技能不需要密钥；用不用联网模型、用哪一家由你决定 |

> **现在还在实验阶段。** 都能在本地跑，但剪出来好不好，还没有经过真实作品和观众评测：
> - 17 条场景工作流和 580 张风格卡是整理好的剪辑方法，效果未经验证；
> - 51 个原子操作里，43 个在注册表中标为合成素材测过，8 个仍是实验状态；另有 1 个生成模型的衔接入口；
> - 调色、Log 转换、胶片质感、中文转写和渲染中断恢复，在真实素材上跑通过。
>
> 评测先从口播剪辑和局部修改两条线开始，进度见[开发状态](docs/development-status.md)。

## 🚀 快速开始

**1. 获取技能库**

```bash
git clone https://github.com/dengxianghua888-ops/reel-scribe.git
cd reel-scribe
```

**2. 让 Agent 读取入口，然后直接说任务**

在 Claude Code、Codex 等能读取本地文件的 Agent 里打开仓库：

```text
请先读取 skills/editing-skill-library/SKILL.md，选择合适的工作流。

我有一段口播视频和字幕，想剪成三分钟左右的知识分享。
先列出建议保留、删除和调整的片段，说明理由；
保留完整观点和自然停顿，先给我剪辑方案。
```

只读取 Skill 不需要任何 API Key，模型和工具由你的 Agent 决定。

**3. 需要实际出片时，打开本地执行器**

```bash
python3 scripts/install_doctor.py --root "$PWD"   # 检查 FFmpeg、numpy 等依赖
```

- 本地 MCP 服务默认提供 `list_skills`、`diagnose_installation` 和 `run_operation` 三个工具，更多工具可以按组打开，配置见[本地接入说明](docs/local-setup.md)。
- 做影视解说可以直接用 [影视解说流水线](workflows/raven-film-recap/douyin-film-recap/README.md)，包含 Storyboard、字幕、渲染和质检。

## 🏗️ 工作原理

```mermaid
flowchart TB
    U[你的一句话 + 素材] --> W[场景工作流：判断该怎么剪]
    S[风格卡：决定怎么讲] --> W
    W --> C[剪辑方案与修改范围：什么能动，什么不能动]
    C --> A[剪辑操作：剪辑 · 字幕 · 声音 · 画面 · 调色]
    A --> R[本地执行器，或你的 MCP、CLI、编辑器]
    R --> V[作品版本 · 执行回执 · 成片读回]
    V -->|再说一句话| W
```

| 目录 | 内容 |
|---|---|
| [workflows/](workflows/) | 17 条按场景组织的剪辑工作流 |
| [styles/](styles/) | 580 张叙事、节奏、声音与视觉风格卡 |
| [atomic/](atomic/) | 52 个素材、字幕、声音、调色、时间线等操作的说明 |
| [contracts/](contracts/) | 输入输出、修改范围与作品交接协议 |
| [runtime/](runtime/) | 本地执行器：渲染、作品版本、写入保护、检查 |
| [registry/](registry/) | 能力索引与任务路由 |
| [scripts/](scripts/) | MCP 服务、安装诊断、打包和检查工具 |
| [harness/](https://github.com/dengxianghua888-ops/reel-scribe/tree/main/harness) | 智能编排（实验中）：理解需求、排步骤、接模型 |
| [evals/](https://github.com/dengxianghua888-ops/reel-scribe/tree/main/evals) | 评测任务、预先登记的方案与模型实测报告；剪辑效果的评测还没有运行 |
| [docs/](docs/) | 接入说明、开发状态、架构方案与真实运行记录 |

## 🤝 参与与许可

- 欢迎在 [Issues](https://github.com/dengxianghua888-ops/reel-scribe/issues) 分享你的剪辑需求、适配经验或问题。觉得有用，点个 ⭐ Star 支持一下；想关注新版本，用 Watch → Releases 订阅。
- 更多文档：[开发状态](docs/development-status.md) · [本地接入](docs/local-setup.md) · [版本发布](https://github.com/dengxianghua888-ops/reel-scribe/releases) · [从旧版迁移](docs/migration-v0.3.md)
- 许可：影视解说制作子集使用 MIT；通用库及部分参考材料另有使用条件，商用或再分发前请看[许可与来源说明](LICENSES.md)。
- 首页演示画面基于 Netflix《Sparks》（CC BY 4.0）制作，[署名与改动说明](provenance/distribution-notices/readme-demo-media-NOTICE.md)。
