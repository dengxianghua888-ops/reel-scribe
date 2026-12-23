# Changelog

## Unreleased

组件版本（含义见[构建与验证](docs/packaging.md#版本号的含义)）：runtime `0.18.0-dev`、MCP `0.2.0`、插件 `0.1.0`、影视包 `0.3.0`。

- 需要注意的变化（第 7 批）：
  - 作品库有了布局 2。旧库照常读取且不被改动，**写入前要先显式执行 `work-version` 的 `migrate`**，否则返回 `WORK_STORE_MIGRATION_REQUIRED`；升级后旧版运行时打不开这个库；
  - 旧的 DeepSeek 专用账本变为只读：可以查状态与结果，新建预算、准备、发送与结算要用新的账本文件；
  - 回执默认不再写 `runtime_source_snapshot` 与 `loaded_runtime_modules`，设 `EDITING_RECEIPT_FULL=1` 可保留到运行时 0.19；
  - 原生 Windows 上执行操作会以 `PLATFORM_UNSUPPORTED` 明确拒绝。

- 改动区间预览与更快的渲染（[路线图第 8 批](docs/architecture-v3/10-roadmap.md#第-8-批进度)）：
  - `work-render` 预览候选时可带 `preview_range`，只渲染与当前作品不同的那几段、新的剪接点和指定的余量，并给出摘录帧与候选帧的对应表；它不能代替完整候选做验收、采用或交付（[规则](contracts/work-contract.md#改动区间预览)）；
  - 渲染时间线不再为每个片段从素材开头解码：MP4／MOV 与 MKV／WebM 直接从片段附近开始，每个素材的声音只解码一次，成片与之前逐字节相同；
  - 逐帧扫描素材时用全部 CPU 核心，结果不变。

- 档位与兜底（[路线图第 7 批](docs/architecture-v3/10-roadmap.md)，只在源码仓库使用，没有用真实模型校准）：
  - 模型档位与十三个旋钮 `registry/harness-tiers.json`；数据外发按类别逐次核对并记账，有仅本地开关；
  - 由模型回答判断节点：候选化、答案与原话双重核对、带原因的重试、投票、升级、故障切换与思考强度；判断规则集中在 `runtime/judgments.py`；
  - 降级阶梯：成片 → 未采用的候选 → 可编辑计划 → 文字方案 → 分析；验收报告新增 `DOWNGRADED` 状态与 `delivery`、`model` 字段；
  - 模拟弱模型批跑 `scripts/run_tier_batch.py` 与任务集 `evals/tasks/tier-set.json`；
  - 向量检索接入（默认关闭）：嵌入接口、本机模型、录制向量，能力卡向量缓存与融合打分；
  - 瘦身入口 `registry/entry-slim.md` 与程序化路由工具 `route_request`，做成开关，默认关闭。

- MCP（[本地接入](docs/local-setup.md)）：支持协议 `2025-11-25`；结果同时给出 `structuredContent` 与文本，工具都声明 `outputSchema`；新增按组开放的操作工具（`EDITING_MCP_GROUPS`，默认关闭），文件哈希与作品版本由服务保管；用官方 Python SDK 作客户端测试。

- 首页说明（[README](README.md)、[English](README.en.md)）按整个仓库的能力重写：能力全景图、17 条工作流的说法示例、口播精剪、局部修改与多画幅的演示、十类原子操作与可靠性说明；其中的数字由测试与仓库核对。

- 工程第三轮（[方案](docs/engineering-review-20261214/02-iteration-plan.md)）：
  - `runtime/store_core.py` 统一 SQLite 的连接、加锁、布局编号与迁移；作品库 `init` 改为写好再改名，中断不留半成品；
  - `model-text-deepseek` 改用通用文本账本的内置配置，兼容入口与错误码保留；
  - 回执里的运行时文件表只列一次，另加整表摘要；未归类的 `KeyError`／`TypeError` 另存 traceback；
  - 顶层 `pyproject.toml` 的可选依赖组；包成员清单由 `contracts/package-rules.json` 生成；CI 拒绝新增 1 MB 以上的文件；
  - CI 新增 `weak-model-batch`、`macos-runtime`、`windows-refusal` 三个作业。

- 调度与效率（[路线图第 6 批](docs/architecture-v3/10-roadmap.md)；调度、复用索引、模板与队列只在源码仓库使用，工具身份缓存与渲染采用在随包的运行时里）：
  - 工具身份缓存：运行中的外部工具按文件状态（设备、inode、大小、mtime、ctime）决定是否重新做整文件哈希，运行开始与结束仍做整文件哈希；版本探测按二进制 SHA-256 在进程内复用；
  - [渲染采用](contracts/render-reuse-contract.md) `render-reuse/1`：调用方装了供体提供者时，`work-render` 可以采用此前一次签名完全相同的渲染的字节，自己重新绑定作品头与素材并重跑技术 QC，`qa_inherited: false`；直接调用运行时不受影响；
  - 并行调度器 `runtime/scheduler.py`：按依赖并行，资源分类占槽、每个作品库单写者、逐节点检查点、中断续跑；中断的提交与建库按读回判定，不盲目重写；X4 达标后它是批跑工具的默认执行器，串行执行器保留为对照；
  - 节点复用 `runtime/memo_cache.py`：只读产出节点按内容键复用，验收门、观察、判断与写入从不跨运行复用；
  - 口播清理、高光、字幕三个场景改由模板编译：机械节点列出选项，一个 `select` 判断挑选，机械节点生成文档；A5 用的规则来自选项节点，不来自它要检查的判断；缺目标时长、逐字稿或字体时追问；局部修订的 A3 与 A5 并行；
  - 全局任务队列 `runtime/task_queue.py`：多个计划共用一个资源分配器，快路径优先、长任务在节点之间让出，运行者死掉后从检查点续跑；
  - A4 的渲染读回同时核对渲染所用文档与读回作品的文档指纹；
  - 测量脚本 `scripts/measure_scheduler.py`（X4 墙钟、重跑复用、中断续跑）；CI 新增 `plan-scheduler` 作业。

- 纯格式化（工程方案 2.5，决策 D6，只改排版，不改行为）：
  - 全仓库 Python 文件用 Ruff 0.16.8 按目录分 7 批格式化：测试；脚本与文档、原子、CI 辅助脚本；验收工具；编辑器适配；运行时；影视子集以外的流程脚本；影视子集；
  - 根目录新增 `ruff.toml`：行宽 120、保留原有引号（改动行数最少）；影视子集沿用自己的 `pyproject.toml`（行宽 100、双引号），并排除按 SHA-256 锁定的原始 CLI 夹具；Markdown 里的代码块不格式化；
  - 每个格式化提交都经 `scripts/ast_equivalence.py` 证明前后 AST 相同，文档字符串逐字不变，并记入 `.git-blame-ignore-revs`；CI `library` 作业新增 `ruff format --check .`；
  - `editing_runtime.py` 的 4 条重新导出语句被拆成每行一个名字后，`# noqa: F401` 移到语句首行，使它仍覆盖整条语句；能力索引中 `runtime/operations.py` 的摘要随之更新；
  - 影视包的渲染与对齐实现摘要由源码计算，格式化之前生成的渲染与对齐缓存会重算一次。

- 标准验收铺开（[路线图第 5 批](docs/architecture-v3/10-roadmap.md)，只在源码仓库使用，不随插件包分发）：
  - A5 内容检查 `runtime/content_checks.py`：冻结区间、字幕排版（含 libass 实际字形的安全区与命名保护区域）、闪帧与计划外黑帧、偏色、剪点爆音、音画错位、整体响度、剪在词中、必留原句、保留文本、高光时长与峰值覆盖、卡点比例；每项为通过、失败、不适用或带原因的未运行。`local-revision` 与新增的 `produce` 验收配置把 A5 设为阻断，快路径仍不运行 A5；检出率不达标的检查可由配置降为观察；
  - A6 扩展到内容类声明：“没有闪帧”“音画同步”“冻结部分没变”等必须有对应的 A5 检查运行并通过，响度与时长数字必须与测量一致，降为观察的检查不能被声称为干净，未运行项必须写出；
  - 缺陷注入 `scripts/inject_defects.py`：10 类缺陷在合成口播上逐类注入，另做 4 种干净对照，统计每类检出率与每项检查的误报率；精简结果入库 `evals/acceptance/defect-calibration.json`；
  - 数值黄金基线 `scripts/check_golden.py` 与 `evals/golden/numeric-baseline.json`：渲染时钟、渲染色彩、LUT 读回与字幕排版共 26 个统计量，按容差比对，不逐像素比较；CI 在 FFmpeg 6.1、7.1 与 8.0 三个版本上各跑一次，每条腿先核对自己运行的版本；
  - 合成端到端任务集 `scripts/run_acceptance_tasks.py`：口播清理、局部修订、快路径、高光、字幕五个场景 12 个任务（含 3 个必须判为失败的反例），答案由程序从生成器的真值给出，每个任务跑 3 次报 pass@3 与 pass^3；
  - 计划执行器：A5 门没有任何检查适用时记为不适用、不中断执行；门失败信息只列出失败、矛盾或未核实的行；局部修订计划的 A5 在提交前对候选预览运行；`work-version` 的 `set-protection` 补成功路径测试；
  - CI 新增 `standard-acceptance`（固定在 Ubuntu 24.04，即校准所用的 FFmpeg 6.1）与 `golden-baselines`（FFmpeg 6.1／7.1／8.0 矩阵）两个作业，`vertical-slice` 改用含 numpy 与 Pillow 的锁定依赖；
  - 缺陷注入的“空重编码”对照在 FFmpeg 7.1 与 8.0 上会被插入一次色彩范围转换（亮度 31–205 变成 4–238），造成干净样本误报；现在给原始帧标明 BT.709 限定范围：本机 6.1（apt）与 7.1、8.0（conda-forge）编出的画面解码后逐字节相同，6.1 上与修复前也逐字节相同。

- 内核与契约（[路线图第 4 批](docs/architecture-v3/10-roadmap.md)，工程方案第二轮）：
  - 运行时内核拆分：`editing_runtime.py` 只留 `run()`、命令行与派发（1582 行降到 187 行），通用部分移入 `contract_core`、`process_core`、`media_tools`、`timeline_render`、`caption_core`，三个媒体操作移入 `media_ops`；内核不导入任何操作模块，原导入路径经重新导出保持可用；
  - 单一操作清单 `runtime/operations.py`：56 个操作各一行（模块、函数、依赖、分支键、副作用、合同、注册入口）；派发改为查表并延迟导入，依赖诊断从清单派生，`verify_library.py structure` 核对清单与注册表、合同、原子说明和成员清单；
  - 56 份请求 JSON Schema（Draft 2020-12，`contracts/schemas/requests/`）与合法／非法示例，CI 逐份校验；差分测试保证 schema 与运行时第一道合同检查的判定一致；运行时本身不依赖 `jsonschema`；
  - 结构化错误：失败回执追加 `error_detail`（`code`、`kind`、`retryable`、`hint`、`details` 等），原 `error` 字符串逐字不变；未知操作给出最接近的 3 个操作名；
  - 能力索引每行追加由清单与 schema 生成的机械字段（副作用、依赖、各分支必填／可选字段）；
  - 复杂度热点拆分：剧情校验改为规则表，批量渲染与作品版本按 `action` 拆分，资源闭包拆出遍历与判定；CI 对这四个文件设 C901 门槛 25；`actions/cache` 升到 v5；
  - 纯格式化当时只备好工具（AST 等价脚本与 `.git-blame-ignore-revs`），之后按决策 D6 执行，见上方“纯格式化”一条。

- 端到端竖切（[路线图第 3 批](docs/architecture-v3/10-roadmap.md)，只在源码仓库使用，不随插件包分发）：
  - [计划图合同](contracts/plan-graph.md) `plan-graph/1` 与六项静态检查（交付模式、冻结目标、类型流、单写者、付费、门覆盖），有错误的计划不执行；
  - 素材简报改为对真实文件实测（`media-inspect` 与 `media-signal-scan`，每次测量留回执）；
  - 计划编译器两个模板：快路径（查看参数、抽帧、提取音频、套 LUT、单段增益或变速）与局部修订（`locate`、`choose` 两个判断节点）；作品类计划先快照素材、读作品、渲染基准、预览候选，A3 通过后才提交，再读回、渲染新版本并过 A2、A4；
  - 串行执行器：每个节点都有回执（执行器节点写 `executor-node-receipt/1`），判断回答必须在程序列出的选项内，绑定后的写入范围再查冻结目标；`trace.jsonl` 与 `plan-run.json` 记录全过程；
  - 验收门 A0–A4、A6 与 `acceptance-report/1`：冻结片段按每帧平均亮度与 0.1 秒 RMS 窗口逐段比较；读回结论为 `verified`、`unverified` 或 `contradiction`；报告最多写“程序验收通过”，A5 内容检查本批一律不运行；回复从报告生成，A6 拦截没有读回支撑的完成声明；
  - 运行时回执在计划执行器下追加 `trace: {trace_id, node_id}`（嵌套运行同样带上），单独调用时不变；
  - 批跑：`scripts/run_vertical_tasks.py` 在确定性合成素材上，用脚本化代理把 20 个任务（快路径、局部修订各 10 个）各跑 3 次，输出 pass^3、重放一致性、调用数与耗时；计划、判断、门结论、提交后的文档、实测期望、静帧、WAV 与解码后的声音须逐字节一致，渲染画面逐帧比较（多线程 x264 在本机约十次有一次编码出略有不同的画面，单线程则每次相同），差异须在容差内；CI 新增 `vertical-slice` 作业。

- 工程护栏（[路线图第 2 批](docs/architecture-v3/10-roadmap.md)）：
  - 派发表、依赖诊断与注册表声明的操作集合由测试锁定一致；`diagnose_installation` 补齐 `host-bridge`、`work-delivery`、`generation-task`、`model-text`、`model-text-deepseek` 五个操作的依赖行（输出新增 `supporting_operations`）；
  - 所有外部进程经同一入口启动；色彩读回、一致性检查、输入转换与同步波形解码改走统一执行通道，失败为 `TOOL_FAILED` 并留诊断文件，取消在 1.3 秒内生效；
  - receipt 追加 `started_at`、`finished_at`、`elapsed_seconds`、`tool_calls[]`，运行时升到 `0.18.0-dev`；基准报告读取新字段，旧回执仍为 `NOT_RECORDED`；
  - 测试环境：缺 CJK 字体时一次性报错并给出安装方式（可用 `EDITING_TEST_CJK_FONT` 指定字体，或 `-m "not cjk_font"` 跳过这些用例），不再静默跳过；测试里的 SQLite 连接全部显式关闭，`ResourceWarning` 与未处理异常警告升级为错误；
  - CI：依赖版本集中锁定在 `.github/ci/`，Dependabot 每周检查；运行时与路由作业改为 Python 3.11／3.12／3.13 矩阵，带 pip 与 apt 缓存，并输出最慢 25 项耗时；新增多风格示例校验；ruff 增加 B905，全部 `zip()` 写明长度语义；
  - 文档纠偏：开发状态页新增“当前工程事实”表，由测试对照注册表、目录与 CI 核对；路由说明不再引用未随包的评测文件；
  - 补测：`sync-offset-measure`（三种方法，已知偏移的合成音轨）、`multicam-plan-compile`、`media-signal-scan`、`evidence-plan-compile`、`event-plan-compile`、`caption-coverage-check`、`cue-alignment-check`、`localization-plan-compile`、`host-bridge`、`work-delivery`、`audio-extract`、`audio-envelope` 都有合成素材的成功与拒绝路径测试；对应 7 个模块分支覆盖率 95%，CI 设 70% 下限；新增测试要求状态为 `local-synthetic-tested` 的每个操作都有测试点名。

- 首页改版：中文首页重写，新增[英文首页](README.en.md)、20 秒演示（动图与高清 MP4）、“说一句话 Agent 就干活”示意图，以及一句话调色、胶片质感、相机 Log、统一影调和中文字幕的前后对比。演示画面由本库原子操作在 Netflix《Sparks》（CC BY 4.0）上生成，[署名与改动说明](provenance/distribution-notices/readme-demo-media-NOTICE.md)。另新增 Issue 模板和社交预览图，Codex 插件说明同步更新。
- 修复 `film-texture-apply` 遇到 2024:2025 这类像素宽高比时把输出写成 1:1、继而拒绝自己的输出：`setsar` 默认把比值约简到 100 以内的分子分母。
- 新增实验性[剧情创作与制作交接](workflows/raven-drama-production/SKILL.md)工作流，复杂工作流增至 17 条。
- 影视解说子集新增 OTIO 受限导出与回读、局部旁白修订、受保护修订与 `render-current`、可选增量渲染缓存、只读 HTML 证据报告，以及离线对齐导入与固定本地 CTC 执行。
- 运行时与 MCP 新增协作取消与进度，并在请求封装、生成任务与文本 Provider 账本、Work／批量／候选字节绑定上持续收紧为失败即关闭。
- 2026-11-17 全仓审查（[记录](docs/20261117-repository-review.md)）：
  - 未归类缺陷也写 FAILED receipt；
  - 绑定已验证的 JSON 控制文件、故事上下文和静帧字节；
  - 修复含 `'`、`\` 路径的字幕烧录；
  - Schema 提示改为 JSON；
  - 影视配置支持 `30000/1001` 等有理帧率；
  - 单次运行内复用相同的解码时钟观察；
  - CI 增加未使用名称检查，并用 `concurrency` 取消同一分支上被新推送取代的运行。
- 色彩层 C0（[规划](docs/color-layer-plan-20261119.md)）：
  - 新增原子 `color-profile-scan`：显式采样，测量影调、剪切、CIELAB、色度、色相分布、调色板、样本漂移和声明区域的矢量示波角；只给数字，不评价好看。
  - `install_doctor` 记录色彩滤镜与 HDR 转换路线的可用性。
  - 新增合成色彩测试素材生成器（tests/runtime/color_media.py）。
  - 影视解说拒绝 HLG/PQ/BT.2020 源（`SOURCE_HDR_INPUT_UNSUPPORTED`）。原先会静默输出偏暗、发灰的 8 位视频。
- 色彩层 C1：
  - 新增原子 `color-grade-compile`，把曝光、白平衡增益、ASC CDL、外部 LUT（含 mix）和整体强度编译为 cube，按可表示性导出 `.cc` 和 CLF，并报告 CIEDE2000 编译误差。
  - `color-lut-apply` 新增可选 `strength`，并改为解析与套用同一份已验证的 LUT 字节。
  - 共享数值模块 `color_numerics`。
  - `color-profile-scan` 合并统计改为按样本流式累加，峰值内存与样本数无关（原实现在 600 帧 × 512² 上限下需数 GB）。
  - `color-grade-compile` 新增曲线（PCHIP，总曲线先于通道）和 HSL 八色相带（在 CIELAB 中调整，带低色度保护）；含这两种操作时 CLF 导出烘焙 LUT3D。
  - `color-lut-apply` 支持 10 位源，全程 10 位处理和输出；结果新增 `bit_depth`，`video` 新增 `pix_fmt`。
  - `still-image-render` 的色彩标签同时写在帧上，不再只依赖输出端选项。
  - 新增色彩层真实素材操作记录（docs/color-real-run-20261119.md），含两轮真实照片操作。
  - 色彩原子接受 sRGB：`color-profile-scan`/`color-lut-apply` 新增 `space: srgb-sdr`，`color-grade-compile` 新增 `interpretation: srgb-sdr-display`，sRGB 的 CLF 用 `monCurve` 精确表示。
  - 色彩层 C2a：WorkDocument 新增可选 `color` 段（`work-color/1`：输入解释、调色层、目标片段、顺序），修订范围新增 `grade_ids`、`color_inputs`，调色层覆盖的源内容变化须复核；`work-render` 在时间线之后、混音/叠层/字幕之前按片段帧区间调色；`color-lut-apply` 新增 `layers` 模式（多层 LUT 按帧区间叠加、32 位浮点、逐区间读回）。
  - 色彩层 C2b：`prepare-local-undo` 支持单独撤销某个调色层的一个字段；`style-recipe-compile` 新增 `color_grade` 参数组（能力 `color-grade`），`style-recipe-preview` 因此可做调色 A/B 预览；`revision-impact-inspect` 新增 `color-grade` 阶段，调色变化只要求重做调色和渲染。
  - C2a 评审修复：分层套用的读回预测不再重复叠加层强度（原先按 s² 预测，正确输出会被判失败）；读回改为逐点取样，不再先平均再套 LUT；调色层覆盖内容按片段 ID 比较，互换片段顺序不再误报需要复核；读回按请求的插值方式预测（原先固定用四面体）。
  - 色彩层 C2c：新原子 `color-consistency-check` 比较同一时间线调色前后的画面，按调用者声明的保护项（色相范围可限定区域，或纯区域）和上限（闪烁、剪切、漂移、有限范围外亮度）形成门禁；作品 `color` 段新增 `protections`、`limits` 与范围键 `color_checks`，`work-render` 在调色之后运行检查，`FAILED` 时中止。
  - 色彩层 C3a：新原子 `color-reference-fit`，按 reinhard-lab、mvgd（MKL）或逐通道直方图把目标帧的色彩统计向参考迁移，拟合为可编辑的 ASC CDL 或逐通道曲线调色层草案，报告迁移前、理想迁移与拟合后的分布距离和拟合残差；不采用、不选强度、不声称像参考。评审修复：直方图曲线合并并列码值后再插值（原先量化素材会偏向分位数区间的一端）；JS 直方图的 a*/b* 范围扩到 ±128，覆盖 BT.709 纯蓝（b* 约 −108）。
  - 色彩层 C3b：新原子 `color-grade-adjust`，把按映射表换算好的色温、色调、亮度、对比、饱和度累计步数转成固定步长、有上限的参数增量，追加到调色层末尾，并在探针色上逐维核对方向；映射表写在调色反馈合同中。
  - 色彩层 C3c：6 张色彩类风格卡新增参数模板（拟合方法、拟合区间、强度上限、反馈调整上限、建议保护项、禁用条件）；`color-reference-fit` 新增可选 `bounds`；参考风格工作流的色彩维度改为可执行链路。
  - 色彩层 C4a：新原子 `color-input-transform`，按调用者声明的 HLG/PQ 输入和显式选择的色调映射算子、峰值，转换为 BT.709 SDR，报告采样帧的实测峰值亮度、超白和色域外比例；作品调色与色彩测量拒绝 HDR 时的错误提示改为指向它。
  - 色彩层 C4b：新原子 `film-texture-apply`，按显式参数依次施加光晕、暗角、颗粒（颗粒带种子可复现），保持帧数与音轨，逐效果读回实际贡献；YUV/RGB 转换使用精确取整，避免整体偏暗。只接受零起点恒定帧率、无旋转的输入，渲染与读回都只读第一条视频流，解码与编码进程受取消和 300 秒无进展监督，输出保留源的样本宽高比。
  - 色彩层 C4c：作品 `color` 段新增可选 `texture`（胶片质感参数），`work-render` 在调色门禁之后、混音、叠层和字幕之前对整个画面施加，读回帧取至多 4 个片段的中间帧；所有片段须声明同一种色彩解释。新增范围键 `color_texture`，影响分析新增阶段 `film-texture` 与分类 `color-texture`，带质感时重新调色也会重做质感。时间线没有传递函数标签时，若所有片段声明了同一种解释，调色步骤按该解释套用并写入对应标签（此前一律按 BT.709）。
  - 色彩层 C4d：新原子 `color-log-transform`，按调用者声明的相机 Log 色彩空间、码值范围和 YUV 矩阵，经带版本号的 OpenColorIO 内置配置与显式选择的显示、视图转换为 BT.709 或 sRGB SDR，报告烘焙误差、读回误差和超出码值或显示范围的比例。依赖诊断新增 `opencolorio` 包，CI 安装 `opencolorio==2.6.0`。
  - `color-log-transform` 新增两种转换来源：按哈希绑定的 `.ocioz` 归档（配置与其 LUT 同在一个文件；普通 `.ocio` 文件仍拒绝），以及调用方提供的厂商 Log 转显示 3D `.cube`（不需要 OCIO，依赖诊断按模式去掉 `opencolorio`）。实现中发现 OCIO 在进程内按归档内路径缓存 LUT 文件，两个归档里同名而内容不同的 LUT 会共用先读到的数据；现在先把归档复制到私有目录并核对哈希，在锁内清空缓存后建立处理器。
  - `color-lut-apply` 分层模式（作品渲染调色）的读回改为在全分辨率逐像素预测、按块平均后比较，块边长至少 8，每帧最多预测 131072 个像素；回执的 `analysis_size` 换成 `block`、`block_stride`、`blocks_per_frame`。原先逐点比较时，一层恒等 LUT 在噪声 σ 为 8/255 的画面上就会超过门禁、中止作品渲染；ARRI 相机片段的读回由 1.32–1.40 降为 0.57–0.60。`color-log-transform` 的块边长同样至少为 8。两处的解码改用同一个带看门狗的逐帧流式读取。
  - `color-log-transform` 的读回改为在全分辨率逐像素预测后按块平均比较（1080p 为 8×8），回执新增 `readback.block`。ARRI 相机写出的 Log C 片段在逐点比较下因传感器噪声被误判失败（2.2–3.0），改后为 0.45–0.52；整体偏暗 15% 的渲染仍被拒绝。真实内容记录新增第三部分：ARRI AMIRA ProRes 4444 Log C 样片，以及用 ARRI 官方 LUT 与相机自己的 Rec 709 输出的对照。
  - 相机 Log 真实内容记录新增第二部分：《Sparks》真实拍摄的 ACES 场景数据编码成 Apple Log 与 S-Log3 后转换，并记录视频范围文件误声明为全范围时回执无法发现的情况。
  - Blender 剪切读回新增 `--grades-output`、`--interpretation`：显式要求时，画面条带上的单个 Color Balance 按调色桥的读取规则读成调色文件，记录宿主与包摘要，与 OTIO 一起发布；默认仍拒绝任何修饰器，其他修饰器照旧拒绝。
  - 色彩层 C4：实验工具 `tools/editor-adapters/blender_color_balance.py`，在剪切导入器生成的 Blender 工程（4.3、5.3 系列）中，把单个 ASC CDL 的调色层写成片段的 Color Balance 修改器，并把 Offset/Power/Slope 或 Lift/Gamma/Gain 修改器读回为 `cdl` 调色层；表达不了的调色层拒绝，不做近似。
  - 修复逐条字幕配方会顺带改写调色层：cue 模式下配方里的调色层必须与作品一致，否则 `CUE_RECIPE_GLOBAL_CHANGE_FORBIDDEN`。调色配方携带已绑定的逐条字幕覆盖时必须完整携带并保留排版约束；配方一次新增多个调色层时按 ID 顺序追加。
  - 修复 `visual-layer-render` 彩色叠层偏色：不透明度改为直接缩放 alpha，叠层全程保持 BT.709 YUVA，不再经过矩阵不一致的 RGB 往返。
  - 新原子 `still-color-normalize`：按内嵌 ICC 用 LittleCMS 把静图转换为无配置文件的 sRGB PNG，可选应用 EXIF 方向；未标记图片只按调用者声明处理。
  - `color-grade-compile` 新增 `highlight_rolloff`（max-rgb / per-channel）。链模型调整为曝光与白平衡不在 1 处裁切，CDL、曲线、HSL、LUT 读入时各自钳位，整链输出末端钳位。由于该原子尚未发布，这次调整没有兼容影响。
  - 色彩测试素材改用 `setparams` 在帧上写色彩标签；CI 上的 FFmpeg 没有写入输出端 `-color_trc`/`-color_primaries` 设置的标签，导致测试失败。
- 兼容性说明：
  - `chat_json` 请求改用 `:schema-json` 意图键，已有工作区重算模型阶段时不会重放旧结果，需要重新 `--allow-remote`；旧键下 UNKNOWN 的发送在核对前会阻止替代请求。
  - 已启用但不存在的故事上下文文件现在直接报错。
  - MCP 对未知协议版本回退到最新支持的 `2025-06-18`。
  - `revision-impact-inspect` 的阶段列表在 `timeline` 与 `caption-layout` 之间新增 `color-grade`，按位置读取阶段的调用方需要调整。
  - `visual-layer-render` 彩色叠层的输出像素会改变（改为正确颜色）。

## v0.3.0-alpha.1 · 2026-09-28

- 将通用剪辑 Skill 库设为仓库顶层，纳入 34 个原子 Skill、16 条复杂工作流及可选 Agent 适配入口。
- 原 v0.2.0 影视解说项目并入 `workflows/raven-film-recap/douyin-film-recap/`；保留运行时代码、测试、Schema、安装器与 MIT 许可。
- 提供可选本地执行器与 MCP 桥接，以及共同来源时钟、音频处理、局部候选／采用／版本检查等当前源码改进。
- 新增面向用户的 README、接入与迁移说明、开发边界和宣传文案。
- 这是源码预览；不是全场景、真人用户链、编辑器兼容或全库效果验收。

旧版详细变化见[影视解说 Changelog](workflows/raven-film-recap/douyin-film-recap/CHANGELOG.md)。原 `v0.2.0` 标签和发行包保持不变。
