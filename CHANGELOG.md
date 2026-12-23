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

- 真实模型实测（[报告](evals/reports/2026-12-23-deepseek/README.md)，合成的说法与数值，只在源码仓库使用）：
  - 瘦身入口的路由正确率：DeepSeek Flash 83.8%（长路由 72.6%），V4 Pro 88.9%（长路由 80.8%），每次请求的 token 约为六分之一；开关默认仍关闭；
  - 两个模型的画像都是 T2；T2 的单次输出上限从 2,048 提到 4,096，其余旋钮不变；OpenAI 未测；
  - 编号候选的提示补了一句：原话没说的细节（几分贝、第几秒）不是拒答的理由；
  - `route_request` 新增 `single_operations`：没有明确的单步操作时，按说法给出最多 3 个候选；
  - 新增 `scripts/run_model_matrix.py`：按上限花费、可续跑的路由、探针与护栏对照；
  - `harness/secrets.py` 与标准库重名，改为 `harness/api_keys.py`。

- 计划只用在编译时的输入上（只在源码仓库使用）：
  - 改现有作品的计划在动手前核对作品版本，作品已被改过就停下，不提问、不渲染、不写入；
  - 口播精剪与加字幕核对逐字稿写的来源就是这次给的视频，不是就停下；
  - 换素材时，中文文件名或重名文件不再共用一个素材 id，之前会悄悄用到先加入的那个文件；同名的两个不同素材会先问；
  - 口播剪切保住素材最开头和最末尾的词，之前会报 `KEPT_WORD_TRUNCATED`；
  - `route_request` 带素材文件时不再报错。
  - “第一段不要降 3dB”不再被当成要降 3dB；只说了不做什么时，会问要做什么；一句话同时点名几段，或排除了某个数值，也不再直接执行；
  - “第二段音乐降低 3dB”改的是音乐轨，之前会降掉这一段的原声；音乐贯穿别的段落、没有单独的音乐轨，或与“原声别动”冲突时先问；
  - “第二段换素材，原声别动”（或“声音别动”“保留原声”）先问，之前会把原声一起换掉；作品有单独的旁白轨时，“人声别动”指旁白轨，照常换画面；
  - “第一段改成 2 倍速，除了画面以外都别动”先问，之前原声会跟着变速；
  - “最后一段降 3 dB”“倒数第二段改成 2 倍速”能直接执行，之前说找不到这一段；“最后把音乐降 3 dB”里的“最后”不再当成最后一段；
  - 口播精剪只按固定规则去掉语气词、停顿和重说的前几遍；原话要按内容删减（“只保留最后一句”）或限定时长时先问，之前要到渲染之后才被验收拒绝；
  - 高光时长写成“十二秒”“0.2 分钟”也能读到；原话还提到素材时长时，不会再把它当成目标时长；
  - 回答“要在哪一版的基础上改”不再报错，会接着请你提供那一版作品；
  - 首选模型联系不上、由低档备用模型作答时，按备用模型的档位决定能不能直接出成片；
  - “音量设为 -6dB”是目标值，直接设成 -6dB，之前会在当前增益上再减 6；
  - 一句话里有两件事而计划只会做一件时先问，之前会漏掉另一件却报告完成；
  - 已经变速过的作品可以继续修改，之前基线渲染会因缺少默认变速工具而失败；
  - 高光总时长短、时刻多时，每段仍包住它的时刻；时刻挨得太近时接成一段，靠近片尾时不越过片尾，之前作品会初始化失败；原话只要欢呼（或闪光）时，验收不再要求另一类；
  - 语速很快时，字幕不会再出现结束早于开始，也不会早于最后一个词说完；素材末尾不足一帧时，字幕与画面一起结束；
  - 只给音频文件也能提取声音、查看素材信息，之前会要求提供视频；
  - 回答“只要分析，还是直接出成片”之后按原话继续往下走，之前会一直重复同一个问题；
  - 模型思考用完输出上限而没写出答案时，重试会加倍额度；之前按“没有作答”处理，额度不变，会再次用完。

- 派生素材的来源校验：调色、去 HDR 与胶片质感在发布结果前再核对一次源文件，中途被改动就失败，不发布结果（#29、#39）。

- 档位与兜底（[路线图第 7 批](docs/architecture-v3/10-roadmap.md)，只在源码仓库使用）：
  - 模型档位与十三个旋钮 `registry/harness-tiers.json`；数据外发按类别逐次核对并记账，有仅本地开关；
  - 由模型回答判断节点：候选化、答案与原话双重核对、带原因的重试、投票、升级、故障切换与思考强度；判断规则集中在 `runtime/judgments.py`；
  - 降级阶梯：成片 → 未采用的候选 → 可编辑计划 → 文字方案 → 分析；验收报告新增 `DOWNGRADED` 状态与 `delivery`、`model` 字段；
  - 模拟弱模型批跑 `scripts/run_tier_batch.py` 与任务集 `evals/tasks/tier-set.json`；
  - 向量检索接入（默认关闭）：嵌入接口、本机模型、录制向量，能力卡向量缓存与融合打分；
  - 瘦身入口 `registry/entry-slim.md` 与程序化路由工具 `route_request`，做成开关，默认关闭。

- MCP（[本地接入](docs/local-setup.md)）：支持协议 `2025-11-25`；结果同时给出 `structuredContent` 与文本，工具都声明 `outputSchema`；新增按组开放的操作工具（`EDITING_MCP_GROUPS`，默认关闭），文件哈希与作品版本由服务保管；用官方 Python SDK 作客户端测试。

- 合并架构 v2.1 阶段 0／1 的工作（写入通道、分组工具、风格包与组件、审查门、评测预登记，条目见下文）与工程评审后的内核：
  - 外部进程只有一个入口：同时支持标准输入、二进制输出、取消与超时，回执最多记 1000 次工具调用，其余计数；
  - 两套可选的 MCP 工具面（`EDITING_MCP_GROUPS` 与 `EDITING_SKILL_TOOL_EXPOSURE`）保持各自行为，不能同时打开；
  - 写入通道与分组工具可以读写布局 2 的作品库；作品有有效租约时，`migrate` 也要带租约；
  - 字幕描边 `outline_px` 与 `write_lease` 写进请求 schema。

- 首页说明（[README](README.md)、[English](README.en.md)）按整个仓库的能力重写：能力全景图与五层能力架构图、17 条工作流的说法示例与投入状态、口播精剪、局部修改、多画幅与画面包装的演示、十类剪辑操作、可选与实验能力、可靠性说明；其中的数字与状态由测试和仓库核对。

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
  - 所有外部进程经同一入口启动；色彩读回、一致性检查、输入转换与同步波形解码改走统一执行通道，失败为 `TOOL_FAILED`（同步波形解码为 `SYNC_DECODE_FAILED`）并留诊断文件，取消在 1.3 秒内生效；
  - receipt 追加 `started_at`、`finished_at`、`elapsed_seconds`、`tool_calls[]`，运行时升到 `0.18.0-dev`；基准报告读取新字段，旧回执仍为 `NOT_RECORDED`；
  - 测试环境：缺 CJK 字体时一次性报错并给出安装方式（可用 `EDITING_TEST_CJK_FONT` 指定字体，或 `-m "not cjk_font"` 跳过这些用例），不再静默跳过；测试里的 SQLite 连接全部显式关闭，`ResourceWarning` 与未处理异常警告升级为错误；
  - CI：依赖版本集中锁定在 `.github/ci/`，Dependabot 每周检查；运行时与路由作业改为 Python 3.11／3.12／3.13 矩阵，带 pip 与 apt 缓存，并输出最慢 25 项耗时；新增多风格示例校验；ruff 增加 B905，全部 `zip()` 写明长度语义；
  - 文档纠偏：开发状态页新增“当前工程事实”表，由测试对照注册表、目录与 CI 核对；路由说明不再引用未随包的评测文件；
  - 补测：`sync-offset-measure`（三种方法，已知偏移的合成音轨）、`multicam-plan-compile`、`media-signal-scan`、`evidence-plan-compile`、`event-plan-compile`、`caption-coverage-check`、`cue-alignment-check`、`localization-plan-compile`、`host-bridge`、`work-delivery`、`audio-extract`、`audio-envelope` 都有合成素材的成功与拒绝路径测试；对应 7 个模块分支覆盖率 95%，CI 设 70% 下限；新增测试要求状态为 `local-synthetic-tested` 的每个操作都有测试点名。

- **冻结扩张（自 2026-11-30 起，到架构 v2 阶段 1 放行为止）。** 依据[架构 v2 决定 1](docs/architecture-v2/README.md#决定记录)与 [v2.1 执行计划](docs/architecture-v2/08-execution-plan.md)。冻结的是“进入路由池或注册为模型可见入口”：新原子、风格卡、风格包、组件、场景卡。照常进行：缺陷修复；`catalog-draft` 目录数据的整理与许可核对；阶段 1 纵切所需的 3 个包装包与约 6 个组件；测量用的评测集与脚本（`evals/`）。破例须在本节逐条写明，格式为“冻结破例：对象；理由；影响范围；批准日期”。
- 架构 v2 契约 v1 草案（工作包 R1.1）：`contracts/schemas/` 下的 `task-spec/1`、`evidence-record/1`、`edit-intent/1`、`write-receipt/1` Schema 与样例，`tests/runtime/test_contracts_v1.py` 校验样例与反例；CI 增装 `jsonschema==4.26.0`。暂不进可移植包。R0.7 现状基线的任务集、判定与预注册草案见 `evals/`。
- 架构 v2 写入通道（工作包 R1.2）：`runtime/write_channel.py` 实现写入租约、`edit.propose`、`edit.commit`、同编号重放与三级读回，账本放在作品旁的 `<store>.channel/`，作品 SQLite 格式不变。`work-version` 的修改型写入（`commit`、`restore`、`set-protection`、`relink-style-resources`）新增可选字段 `write_lease`：该作品有有效租约时，不带此租约的写入返回 `WORK_LEASE_HELD`；没有租约时行为不变。`edit-intent/1` 草案补 `set_clip`、`trim_clip`、`edit_caption`。暂未注册为 MCP 工具（R1.3）。测试 `tests/runtime/test_write_channel.py`：R0.7 的十个基线任务经通道提交，同一判定器判定全部通过、无锁定违规。不属于冻结破例：没有新增路由条目或模型可见入口。
- 架构 v2 工具组 v1（工作包 R1.3）：`runtime/tool_groups.py` 提供 `work_*`、`edit_*`、`render_*`、`review_check`、`media_*`、`transcript_import`、`style_*` 分组操作，`describe` 与 `invoke` 下钻，以及 `atomic`、`composite`、`drilldown` 三档暴露开关（`EDITING_SKILL_TOOL_EXPOSURE`）。分组档按作品 ID 与工作区相对路径工作，哈希、版本、写入租约与运行目录由运行时持有，所有写入经写入通道；`EDITING_SKILL_WORKSPACE` 指定工作区，`.mcp.json` 增加这两个变量名。写入通道新增 `undo_edit`（按字段三方比较的局部撤销）与 `edit.discard`；`edit-intent/1` 草案同步加入 `undo_edit`。默认档仍为 `atomic`，即原有三个工具，行为不变；冻结期内不改默认，因此不属于冻结破例。M1 放行后随 R1.6 改默认。测试 `tests/runtime/test_tool_groups.py`。
- 架构 v2 入口瘦身（工作包 R1.4）：新入口 `skills-v2/editing-skill-library/SKILL.md` 只常驻硬规则、工具组摘要与检索门控，估算约 1,600 token；场景卡与方法卡由 `runtime/card_index.py` 检索（注册描述、各自 `SKILL.md` 全文与 `router.md` 中点名的段落），分组档新增 `guide_search`。E3 无门控对照在 `evals/variants/entry-ungated/`。插件仍加载现行入口，`router.md` 未改，阶段 0 基线不受影响；M1 放行后随 R1.6 替换。测试 `tests/runtime/test_entry_v2.py`。
- 架构 v2 两张活跃场景卡（工作包 R1.5）：`skills-v2/cards/raven-speech-edit/`、`skills-v2/cards/raven-local-revision/`，写明何时用与不用、退出条件与反例，步骤按工具组。现行卡未改，M1 后替换。写入通道新增 `set_caption_style`、`restore_version` 与冻结引用 `positions:<片段>`、`duration`；`edit-intent/1` 草案同步。词级意图 `trim_words`、`restore_words` 尚未编译，执行计划加 R1.2b。
- 架构 v2 词级意图（工作包 R1.2b）：写入通道编译 `trim_words` 与 `restore_words`。意图带逐词稿（`word-transcript/1`）文件；切点落在被删词两侧停顿的中点，两侧不足两帧时拒绝；保护词、估计时间的稿子、跨片段的词都拒绝；字幕与锚定声音重挂到保留的部分，字幕文字不自动改并在回执中列为待核对；恢复按切口接回。分组档新增 `transcript_words`。`edit-intent/1` 草案中这两个操作增加 `transcript`（与可选的 `boundary_evidence`）参数。测试 `tests/runtime/test_word_edits.py`。
- 架构 v2 程序硬门（工作包 R1.9）：`runtime/review_gates.py` 提供 B0、合规、中文排版三道门，`review_check` 改为调用它们并按用途区分：技术完整性始终拦截，字幕时长与阅读速度、响度与真峰值、排版与合规在 `purpose: release` 时拦截，预览时列为提示。B0 含“音轨不短于画面减一帧”，即 11-30 截尾缺陷的回归检查。合规门读 `drama-post-handoff/1` 的生成内容声明与交付清单，以及新契约 `compliance-signoff/1`（合规负责人本人填写，只有广告用语初筛可豁免）。测试 `tests/runtime/test_review_gates.py`。
- 架构 v2 偏好事件（工作包 R1.14）：`runtime/preference_log.py` 记录 `preference-event/1`。须有用户本人写的 `preference-consent/1`（新契约，按事件种类授权，可撤回）；采用与撤回由写入回执派生，用户手改由会话期间的人工版本派生，盲评、方向与选片经下钻工具 `prefs_record` 记录；只存特征与哈希，不存路径与原文；`prefs_forget` 删除。测试 `tests/runtime/test_preference_log.py`。
- 架构 v2 打包迁移准备（工作包 R1.6）：默认工具面改由 `contracts/tool-surface.json` 决定（现为 `atomic`，行为不变），MCP 服务与工具组都读它；`scripts/activate_v2.py` 在 M1 放行后一条命令换上 v2 入口、两张场景卡、`drilldown` 默认档与 v2 插件说明，先存档旧版；`scripts/check_plugin_surface.py` 核对插件说明、首页与注册数、默认工具面。修正插件说明与中英文首页的原子操作数：52 → 51（另有 1 个可选生成适配）。MCP 打包测试改为显式指定原子档。
- HTML 组件渲染（工作包 R1.10 前置）：`tools/html-render/` 锁定可选依赖 HyperFrames 0.9.58（Apache-2.0，`npm ci --ignore-scripts` 安装，不进可移植包）；`runtime/html_render.py` 在渲染前检查组件规则（只用 CSS 与 WAAPI、不引用外部网址、字体随组件携带、检查零警告），并始终离线渲染。可行性报告 `docs/architecture-v2/reports/hyperframes-spike.md`。
- 风格最小集增量一（工作包 R1.10）：`runtime/design_tokens.py` 解析设计系统；`runtime/component_render.py` 校验组件属性、绑定字体子集、填模板并离线渲染；`styles/facets/` 下三个设计系统（含新写的 `bold-type-yellow`）与两个组件（`spec-table`、`quote-giant`），`styles/fonts/fonts.json` 字体登记。状态均为 `draft`，不进路由池，不属于冻结破例（阶段 1 纵切所需）。测试 `tests/runtime/test_components.py`，含两张黄金帧。
- 风格最小集增量二（工作包 R1.10）：`visual-layer-render` 接受带透明通道的图层（`yuva420p`、ProRes 4444），按“透明度 × 不透明度”叠加，底层仍须不透明；`component_render.render(alpha=True)` 输出透明底 ProRes 4444 MOV，组件可叠在人物画面上。现有叠层测试全部不变。其余四个组件 `value-callout`、`number-impact`、`highlighter-stroke`、`margin-note`，各有黄金帧；组件声明运动类型，设计系统不允许时拒绝（`MOTION_NOT_ALLOWED`）。`styles/packs/` 下基础包与三个包装包，`runtime/style_pack_compile.py`（v0）把包、素材画像与剪辑映射编译为 `style-plan/1`：信号按剪辑映射到成片时间、规则匹配、按优先级与密度调度、按人脸对侧与字幕带求版位；放不下的事件写明原因并降级，未建成的节奏、字幕、影调、声音刻面记入 `degrades`；同一输入字节相同，`stale` 指出哪些输入已变。计划不自动应用。全部为 `draft`，不进路由池，不注册为模型可见入口，不属于冻结破例。测试 `tests/runtime/test_alpha_layers.py`、`tests/runtime/test_style_pack_compile.py`。
- 风格最小集增量三（工作包 R1.10）：写入通道编译 `apply_style_plan` 与 `set_component_props`（`runtime/style_apply.py`）。应用风格计划时核对画布、剪辑映射与刻面摘要，把每个已排事件渲染成透明图层，锚定到所在片段，替换作品中以 `style.` 开头的图层，实例信息记在 `notes.style_plan`；改一个实例的属性只重渲染这一个图层，其余图层、原声、字幕不变。渲染按内容寻址缓存在 `<store>.channel/style-layers/`。`runtime/style_route.py`（v0）按 05 章四步在三个包里选方向：资格过滤、加权适配分、最大边际相关选出稳妥／特色／反差，并给出证据与代价；品牌、系列记忆与俗套扣分尚无输入，记中性值并写明。三个包补上各自的方法、节奏、字幕、影调、声音刻面引用、适配谓词与风格向量（取自设计样例）。不注册为模型可见入口，不属于冻结破例。测试 `tests/runtime/test_style_apply.py`、`tests/runtime/test_style_route.py`。
- 修复 `visual-layer-render` 叠多个图层时后面的图层出现时间错位：可见区间原按 FFmpeg 的帧序号 `n` 判断，从第二个串联叠加起 `n` 与主画面帧号不再一致，从第 52 帧开始的图层实测约在第 104 帧才出现，或提前消失。现改按主画面时间判断（留半帧余量；主画面已校验为零起点恒定帧率），25 与 30000/1001 帧率下逐帧边界正确。单图层不受影响。回归测试 `tests/runtime/test_overlay_chain.py`；在应用风格计划的端到端测试中发现。缺陷修复，不属于冻结破例。
- E6 复跑脚本（工作包 R1.10）：`evals/e6/arms.py` 在同一剪辑结果上做出 B1-P 与各包装包的成片（经 `work-render` 预览候选，作品不变），每组做同一步交付（`loudnorm` 两遍归一到 −14 LUFS、−1 dBTP），写出每组摘要与响度、只按字母命名的盲评文件与揭盲表；B1-P 定义写在 `evals/e6/b1p.json`。`evals/e6/b1a.py` 为 B1-A（无包自由发挥）写任务单与批跑清单，宿主入口用新的对照变体 `evals/variants/no-pack/`。阶段 1 里字幕、影调、声音刻面未建，各组共用基线字幕与剪辑结果的影调和声音，组间只差组件；定义里写明刻面建成后要改。说明见 `evals/e6/README.md`。
- 作品字幕样式新增可选字段 `outline_px`（黑色描边像素宽，0–20），`caption-burn` 同步接受；缺省为 1，与此前所有字幕逐字节一致。B1-P 规定 1080 短边下 2 px 描边，原先无法表达。v2 入口的 `edit_apply` 操作列表补上 `apply_style_plan`、`set_component_props`（E3 对照变体同步）。
- 接点修复原子（工作包 R1.8，`runtime/cut_points.py`）：`cut-point-snap` 把候选剪点吸附到 ±40 ms 内能量最低处、再到 1 ms 内的过零点，不进入也不跨越保护词，落在保护词内的剪点拒绝；`breath-policy` 按节奏处理词间停顿（紧凑讲解压到约 120 ms，陪伴类保留 250–400 ms，正式讲话不动，从不加长），气口要么整段保留、要么整段删除，从不切在气口中间，输出待删的源区间；`room-tone-fill` 用素材自己最安静的一段底噪循环填补数字静音，边缘淡入淡出，有画面时画面直接复制。测试用种子生成的类语音信号与黄金值（`tests/runtime/test_cut_points.py`）；真实语音的黄金样例随 `zh-cut-truth` 标注产生。按 `visibility: internal` 处理：冻结期内不进注册表、路由池与 `run_operation` 分发，不属于冻结破例。
- E6 预注册草案 `evals/prereg/E6.md`：组别、两段式判定、按风格路由分配素材、盲评流程，以及两个待定项（B1-A 的工具面、B1-A 能否用组件）。
- E6 的两项决定（2026-12-02，用户确认）落地：工具组支持评测用的隐藏列表 `EDITING_SKILL_HIDE_TOOLS`，列出的工具不列出、不能说明、不能直接或经 `invoke` 调用，B1-A 组隐藏风格卡与导引检索；写入通道新增 `add_component`（不经风格包直接加一个组件，检查与包相同：属性、版位、动效、时长）与 `remove_component`，下钻工具 `style_components` 列出组件与设计系统。`edit-intent/1` 草案同步；各档列出的工具数不变（17、19）。B1-A 清单改用 `drilldown` 档。
- 写入通道新增 `remove_ranges`：删去停顿里的源区间（如 `breath-policy` 的计划）。每个区间须落在同一段内，两侧各留至少一帧；给了逐词稿时区间不得碰到任何词；字幕与锚定声音按 `trim_words` 的规则重挂（切分与重挂的代码抽成两者共用）。`edit-intent/1` 草案同步。测试 `tests/runtime/test_remove_ranges.py`：紧凑讲解的气口计划经通道提交后，作品恰好缩短所删的总长，两条字幕仍落在原来的词上。
- 阶段 1 报告框架 `docs/architecture-v2/reports/stage-1.md` 与看板脚本 `evals/dashboard/stage1.py`（工作包 R1.15）：放行条件逐条写明现状、证据与还差什么；看板只收能读到的事实与回执数据，缺的写“未记录”。
- 阶段 1 实验预注册草案补齐：`evals/prereg/E2.md`（组合入口）、`E3.md`（路由瘦身）、`E5.md`（两张场景卡）、`E7.md`（评审器校准），与已有的 E1、E6 同一格式；均为草案，开工前填模型版本、预算与人选。
- E2 任务集 `evals/tasks/e2-revision/`：在 R0.7 的作品上加第 6 段口播与逐词稿；10 个新常规任务（按词删、字幕样式、缩短停顿、一句话两处修改、字幕时间）与 10 个例外任务（与约束冲突、作品正被编辑、对象不明、只有下钻能做、撤销遇到后来的手改）；判定沿用 R0.7 并扩展为精确、按性质与“不应写入”三种；三档各一页工具对照；批跑清单 `evals/prereg/E2.manifest.json`。脚本宿主在三档检查每个任务可解，粗心的宿主必须被判出（`tests/evaluation_cases/test_e2_tasks.py`）。
- E5 任务集 `evals/tasks/e5/`：局部修订卡复用 E2 的 20 个任务；口播精剪卡新建 20 个，跑在 7 段由词表生成的合成口播上（逐词时间已知）：去口头禅与口吃、该留的犹豫、重说与改口、保留条件否定与数字的缩短、应停下来问的情形与参数齐全的直接操作。判定按词：该删的不在、该留的完整、顺序电平不变、时长在限。脚本宿主检查可解，四种粗心做法必须判出（`tests/evaluation_cases/test_e5_tasks.py`）；批跑清单 `evals/prereg/E5.manifest.json`。
- E7 片段集的程序部分 `evals/e7/`：六类已知缺陷注入（字幕压脸、出安全区、接点咔哒、组件遮脸、音画不同步、错字，各带位置记录）、按预注册配比生成 200 项片段—问题清单（评审只见编号，答案与组别另存）、评分（κ 与区间、人与人 κ、换位翻转率、缺陷检出、预筛判定）。公开素材获取 `evals/materials/`：Commons 候选登记与获取脚本，逐个文件核对许可（只收 CC0、公有领域、CC BY、CC BY-SA），媒体不进仓库，锁文件记 URL、许可、作者与 SHA-256。测试 `tests/evaluation_cases/test_e7_set.py`、`test_materials_fetch.py`。
- 公开素材（R0.11）：`evals/materials/fetch.py` 在云端可用：传输改用 curl（同一 User-Agent 下 Commons 对 Python urllib 返回 429、对 curl 返回 200），请求间隔 3 秒，429 按 Retry-After 等、每个请求最多三次且 User-Agent 不变；遍历跟随子分类，标题去重；许可核对按 URL 长度分批（中文标题 50 个一批会 414）；`openings` 用 HTTP Range 只下载文件开头并切出首段，按短名单名次、并入锁文件；遇到 Wikimedia 的媒体限流页（要求联系 noc@wikimedia.org）立即停止。新增 `evals/materials/select.py`：按 `evals/resources.md` §四 选 E6 首段候选（CC0、公有领域、CC BY；1–10 分钟；单人讲述；排除题材；同一录制只算一条；每个来源设上限；人物层面待组织者核对）并核对首段的正脸与人声占比。`evals/e7/clips.py` 从首段切干净片段并检测人脸框，注入记录写明框的来源。2026-12-07 结果：10 个分类、2,538 条候选许可全部核过，按规则合格 90 条，短名单 63 条；首段媒体因云端出口被限流未取到。测试 `tests/evaluation_cases/test_materials_fetch.py`、`test_materials_select.py`、`test_e7_set.py`。
- E6 首段素材（R0.11）：本地网络下载短名单前 48 条的 60 秒首段，正脸与人声核对通过 27 条；补下载后短名单 89 条全部下载，核对通过 46 条，去重后 E6 单元 44 个，锁文件 `evals/materials/materials.lock.json`。`select.py` 的“同一录制”判定改为忽略开头日期、标点与空格（核对通过的里有两对重复上传）；新增 `shortlist --extend`（保留已有名次，把其余合格候选接在后面，短名单 89 条）、`units`（核对通过、未被核对排除、每段录制一条，现为 25 个单元）、`review-sheet` 与 `apply-review`（缩略图与人物核对表，填好后写回锁文件）。E7 字幕注入在 macOS 上也能找到中文字体，可用 `E7_CAPTION_FONT` 指定。
- E6 素材准备（工作包 R1.10、R1.13 前置）：三个画像原子按 `visibility: internal` 落地，冻结期内不进注册表、路由池与 `run_operation` 分发。`runtime/content_signals.py`（`content-signal-extract`）：数值与单位、规格对用确定性规则，日期、序数与“一个”“有一天”“一度”这类日常说法不算数值，“三十多年”“大约 5 公斤”记 `approximate` 并降置信度，同一数值每次出现各成一条；主张、转折、引语、限制、强调词等由模型按 `content-observations/1` 作答，校验转写哈希一致、模型身份已填、词 ID 存在且连续，只作候选。`runtime/subject_zones.py`（`subject-safe-zone-detect` 的人脸部分）：每秒一帧取最大正脸，按头肩宽（脸宽 3 倍）判断哪侧空出三成画面，正脸出现在不到一半的帧里时不判断。`runtime/material_profile.py`（`material-profile-build`）：聚合为 `material-profile/1`，派生指标都能由画像里的信号与转写复算，模型没看过的指标不写而不是记 0。`evals/e6/prepare.py` 把每个 E6 单元做成剪辑结果（第一个词前到留够 30 秒的最后一个完整句，整句字幕，基线字幕样式）、作品库、画像与风格路由，按预注册（资格可用、适配分不低于 0.35）分配包，并写出 B1-A 的素材清单与每条素材的 `arms.py` 命令；转写用本地 `speech-transcribe-local`，脚本可生成它要的模型锁与环境锁。`arms.py` 的基线字体也在 macOS 用户与系统字体目录里找 Noto Sans CJK SC Medium。测试用合成口播与替身人脸检测（`tests/runtime/test_content_signals.py`、`test_material_profile.py`、`tests/evaluation_cases/test_e6_prepare.py`）；真实首段上的转写准确率与信号召回、精确未测。
- 首页口径与内部状态对齐（2026-12-08 整体复核建议第 1 条）：中英文 README 增加“现在还在实验阶段”的说明；场景表加“开发状态”一列（阶段 1 主线、下一阶段、独立维护、并入短剧技能、暂停投入，依据架构 v2 第 03 章），17 条工作流全部列入；能力一览写明原子操作的测试层级，风格卡标“已编写，未经评测”。同日首次覆盖率统计（含子进程）发现，注册为合成素材测过的 43 个原子里有 7 个在本仓库没有任何测试，README 改为“43 个在注册表中标为合成素材测过，其中 7 个本仓库还没有对应测试”，补测列为 R0.21。[开发状态](docs/development-status.md)新增真实素材技术验证记录的索引。`scripts/check_plugin_surface.py` 新增两项核对，在 CI 中执行：README 里的成熟度数字等于注册表，场景表的状态等于 `runtime/card_index.py` 的 `SCENARIO_STATUS`。
- 架构 v2 [09 整体复核与迭代计划](docs/architecture-v2/09-iteration-plan.md)（2026-12-08）：记录场景覆盖、能力效果、工程进展与质量的复核结论，以及 R0.11 素材来源集中、E7 无人脸片段配到压脸缺陷、两条判定修复分支未合并等新情况；增补工作包 R0.14–R0.21、R1.11a、R1.16–R1.18，接在 08 章编号之后，08 章的门槛与日历不变。复核建议第 4 条（暂停扩张代码面）暂不纳入。
- 评测判定修补（09 章 R0.15、R1.11a）：合入两条修复分支。E2 口播任务里口播以外的片段被删、换或挪位记为 `frozen-clips-changed`；E7 `score.py` 在证据不全（缺人工参照、模型漏答或答案无效、重复作答）时不放行初筛，并列出缺的编号。E7 `build_items.py` 的字幕压脸、组件遮脸只配检出人脸框的片段，不够时改成用得最少的其他缺陷并报告缺口；此前没检出人脸的片段也可能被注入压脸缺陷，压在默认框上，缺陷名不副实。
- 计数与 macOS（09 章 R0.19、R0.20）：新增 `scripts/check_counts.py`，文档里紧跟数字的计数标记（如 `44<!--#materials.e6-units-->`）必须等于从注册表、素材登记与锁文件算出的值，`tests/packaging/test_counts.py` 在 CI 执行；`evals/materials/README.md` 增加带标记的“当前计数”。CI 新增 macOS 任务，用 Homebrew 的 FFmpeg（`ffmpeg-full`，见下一条）与 Noto Sans CJK SC 跑评测脚本相关测试。修复 R0.7 初态脚本在 macOS 上找不到字幕字体：原先只在 Linux 字体目录里找 `NotoSansCJK-Regular.ttc`，批跑器又给每次运行换了 HOME；现在也找 Homebrew 的 `NotoSansCJKsc-Regular.otf` 和账户真实家目录下的字体文件夹。
- 安装自检报出缺少字幕滤镜（09 章 R0.20）：macOS 任务首轮失败，原因是 Homebrew 现在的 `ffmpeg` 包不带 libass 与 freetype，没有 `ass`、`subtitles`、`drawtext` 滤镜，`caption-burn`、静态字幕版位检查与 E7 注入都会在 FFmpeg 处报错。`install_doctor` 新增 `ffmpeg-caption-filters`：缺 `ass` 时记为 `MISSING`，并给出换用带 libass 的版本（Homebrew 为 `ffmpeg-full`）的办法；`caption-burn` 与带版位约束的风格配方、局部撤销把它列为依赖，缺时自检报 `DEPENDENCY_BLOCKED`，不再显示依赖齐全。CI 的 macOS 任务改装 `ffmpeg-full`，并在跑测试前核对这三个滤镜。
- 覆盖率基线（09 章 R1.16）：`scripts/coverage_baseline.py run` 用带 `.pth` 钩子的虚拟环境跑 pytest，子进程（含 `python -I`、只留 PATH 的）都计入；打包测试在临时副本上运行的脚本记到逐字节相同的仓库文件上。`compare` 列出低于基线的模块，只报告不拦截。`adopt` 从 CI 任务日志取记录作基线。基线 `docs/architecture-v2/reports/coverage-baseline.json` 取自 CI（本地完整环境多装了 HyperFrames、scipy、OpenCV，数字偏高，只作参考）：全部 83.3%，`scripts/` 由首次统计的 46% 变为 77.9%（主要是口径）。CI 新增 `coverage-record` 任务（分支推送时跑，上传记录与比较结果，阶段 1 模块下降时加警告注释）；`runtime-and-packages` 增装 `coverage==7.6.10`，让钩子的端到端测试在 CI 里执行。
- 新代码的静态检查（09 章 R1.17）：`scripts/check_new_code_style.py` 用 ruff 检查 E701、E702、C901（阈值 15）与 B 规则。启用时已有告警的 136 个文件列在 `scripts/style-legacy.txt`，不检查也不批量重排；其余文件（含以后新增的）必须零告警，名单里的文件改干净后提示移出。CI `runtime-and-packages` 执行，`tests/packaging/test_new_code_style.py` 覆盖判定逻辑。
- 补测 10 个原子操作（09 章 R0.21）：注册表标为合成素材测过、但本仓库没有测试点名的 `sync-offset-measure`、`multicam-plan-compile`、`media-signal-scan`、`event-plan-compile`、`caption-coverage-check`、`cue-alignment-check`、`localization-plan-compile`、`audio-extract`、`audio-envelope`、`evidence-plan-compile`，在 `tests/runtime/test_operation_smoke.py` 各有一条经 `editing_runtime.run` 的合成素材用例和一次拒绝。`scripts/check_plugin_surface.py` 新增核对：标为合成素材测过的原子必须在 `tests/` 里被点名，在 CI 中执行。中英文 README 删去“其中 7 个还没有测试”的说明。
- E6 素材的来源规则落到脚本（09 章 R0.17、R0.18）：`evals/materials/select.py units` 跳过有硬字幕的单元，同一机构超过一半时，按名次靠后的不入选（按机构计）；核对表加硬字幕、台标、记者提问或资料画面三列，标 ok 的行必填；`shortlist --max-seconds` 放宽时长上限（补充渠道 ①），同一议程轨里不同讲题的演讲各算一条，题材排除补上几位领导人的名字与“专制”“政治”。登记重筛后新增 8 条长视频候选（名次 90–97）。按新规则，现有 44 个单元只剩 10 个，锁文件暂未重写，缺口与建议见 09 章 §八。
- E6 补充渠道 ②：自录口播（09 章 §八 决定，2026-12-08）：公开素材按来源规则最多约 26 个单元，不够第一段的 72 个，所以自录现在启动，人数 25–30，哪个包先凑够 24 条就先评哪个。`evals/materials/self_recorded.py` 把组织者收来的录制截成与公开素材相同的 60 秒首段（25 fps H.264/AAC，编码代码与 `fetch.py` 共用）并写进锁文件（2026-12-09 起只写仓库外的私有锁副本，见下一条）；录制须为横屏、宽至少 1280、有声音、不短于 60 秒；表格只接受规定的列，多出姓名一类的列即拒绝；锁文件只记同意书编号、原文件与首段的哈希和四项分层标签，不记姓名与原文件名。每个编号一条录制，核对不通过的可以用同一编号重录替换并保留名次；`withdraw` 删除撤回者的记录、首段与派生目录。每条自录各算一个来源，不受同一机构上限影响。同意书只覆盖 E6，`evals/e7/clips.py` 切 E7 片段时跳过自录条目。`evals/materials/self-recording.md` 写明招募、三种提纲、录制要求与命令；`evals/resources.md` §三 加录制同意书要点（说明转写文字与画面可能交给云端 AI 服务处理、评审可能认出本人、保存期限与撤回）；E6 预注册加一条按来源分列胜率的稳健性检查，不改主判定。测试 `tests/evaluation_cases/test_self_recorded.py`。
- 自录素材只留在仓库外（Codex 复核分支 `dot/e6-private-self-recording-20261209`，2026-12-15 合入）：仓库是公开的，自录条目即使不含姓名，同意书编号、哈希与分层标签一旦提交，撤回后也删不掉 Git 历史。`self_recorded.py` 现在只接受不在任何 Git 仓库里的路径（锁、表格、原片、缓存、派生目录都查，也拒绝符号链接），在写任何东西之前就拒绝；`template` 不覆盖已有表格；表格有重复列、行宽不对、引号或编码错误时整体拒绝，报错里不带单元格内容。自录指南改为先复制一份私有锁副本，之后都对这份副本操作；公开锁文件只登记公开素材，`check_counts.py` 只核对公开计数。同意书“记录什么”一段同步改写。
- 工程评审第一轮（2026-12-14 评审，见 09 章 §八 对账）在本分支补做的部分：安装自检接受运行入口分派的全部 56 个操作——`work-delivery`、`host-bridge` 与生成适配器的 `generation-task`、`model-text`、`model-text-deepseek` 此前被当作未知操作拒绝；现在有本地依赖行，所选操作写在 `selected_operation`，调用外部服务的三项仍报 `CONDITIONAL_DEPENDENCIES_UNKNOWN`（不探测服务、凭据和网络）；`tests/runtime/test_operation_consistency.py` 从语法树读出分派表，与注册表和依赖表三方比对。颜色回读（`color_ops`、`color_check_ops`、`color_input_ops`）与多机位同步解码改走 `exec_tool(binary=True)`：此前 FFmpeg 失败变成 `INTERNAL_ERROR`，卡住时取消要等 600 秒（同步 300 秒）超时，源绑定也看不到这次读取；现在报 `TOOL_FAILED`（同步仍报 `SYNC_DECODE_FAILED`）并写 `tool-termination-N.json`，取消约 1 秒内生效，`-ss` 位置不变；`test_process_channel.py` 用假 FFmpeg 验证，5 条在旧代码上都失败。测试里 43 处 SQLite 连接改为 `closing(...)` 关闭（另有一处图片未关）；运行时 `work_ops.connect`、偏好记录与写入通道账本在打开后第一条语句就失败时（库文件损坏或被锁）不再把连接留给垃圾回收，错误码不变，`test_connection_cleanup.py` 的三条失败路径用例在旧代码上失败。Python 3.13 全量运行的 ResourceWarning 由约 230 条降到 0（2174 通过、12 跳过）。CI 用 3.12，不报这类警告，所以加了源码检查 `tests/packaging/test_test_hygiene.py`：测试里的连接要么用 `closing` 包住，要么赋给变量自行关闭，直接当参数传入或裸用 `with ...connect(...)` 都会被拦下。`runtime/requirements-analysis.txt` 原写只有 `sync-offset-measure` 需要 numpy，实际颜色、胶片质感、静帧等操作都要；改为与 CI 同版本的 numpy、Pillow、opencolorio，并注明各自用于哪些操作、以 `install_doctor.py` 为准。`host-bridge`、`work-delivery` 补测试（`test_host_bridge.py`、`test_work_delivery.py`，覆盖率由 0 升到 95%、99%），包括宿主手改冲突、补丁范围、只追加的选定记录、证据逐项复核、作品前移后回落；桥接对作品的 `color` 字段明确拒绝（`WORK_FIELD_UNSUPPORTED`），宿主适配器动工时再定映射。回执计时与工具调用轨迹（1.3，2026-12-16 用户同意升版本）：runtime 升到 `0.18.0-dev`，`operation-receipt/1` 只增字段 `started_at`、`finished_at`、`elapsed_seconds` 与 `tool_calls[]`（经统一进程执行启动的每个进程：可执行文件名、参数摘要、耗时、退出码、终止原因；超过 1000 条只计数），嵌套运行各记各的；`scripts/report_benchmark.py` 读这些字段，逐条给出耗时、调用数与 FFmpeg 次数，合计只在所覆盖的回执都有记录时给数，旧回执仍为 `NOT_RECORDED`。接点、素材画像、主体安全区、HTML 渲染与审查门里还有直接调用 `subprocess` 的地方，不进轨迹，见[操作合同](contracts/operation-contract.md#回执与-qc)。
- 合入两个以本分支为目标的草稿修复（#40、#41，2026-12-17）：评测汇总 `evals/harness/summarize.py` 遇到重复的运行记录或判定记录直接拒绝（`DUPLICATE_RUN`、`DUPLICATE_VERDICT`），带锁定对象违规的判定一律不算通过。写入通道切分片段时（`trim_words` 与 `remove_ranges` 共用这段代码），新片段编号不与已有编号重复；片段边缘只留下一部分的词仍算有声，切点会切到它时报 `JOIN_TOO_TIGHT`；声音锚点落在被删的画面里时报 `AUDIO_ANCHOR_IN_REMOVED_REGION`，不再挪到下一个保留帧。
- 其余外部程序调用改走统一进程执行（工程评审 1.2 的同类问题，2026-12-17）：接点吸附与补底噪（`cut_points`）、素材画像（`material_profile`）、主体安全区（`subject_zones`）、审查门的响度测量（`review_gates`）与 HTML 渲染（`html_render`）共 10 处调用改用 `exec_tool`。取消与超时会停掉整个进程组，HTML 渲染时浏览器子进程一并停止；这些调用记入回执的 `tool_calls`，失败时写 `tool-termination-N.json`。接点与渲染的错误码不变，响度测量失败仍记为未知；素材画像与主体安全区原先抛 `CalledProcessError`，现在报 `NOISE_FLOOR_DECODE_FAILED`、`PROBE_FAILED`、`FRAME_DECODE_FAILED`。`exec_tool` 新增 `input`（经标准输入写入字节）与 `check=False`（非零退出交给调用方，取消与超时照常报错）。标准输入不经 `communicate()`：最初的写法依赖它在超时重试时接着写，Python 3.13 才这样做，CI 用的 3.12 会停在第一批 64 KiB，补底噪与 2 MiB 回显测试在 CI 上超时（db6c1db），本地 3.13 未复现。现在由单独的线程以非阻塞方式写入，超时或取消时停止并关闭管道，写入出错照实报出（草稿 #48 的实现，取代本分支 f212c17 的阻塞线程写法）；3.12 与 3.13 上都通过。
- PR #45 自动评审的 13 条意见（2026-12-20，均已核实并修复，每条有在旧代码上失败的测试）：E7 从 E6 导入 A/B 对时按素材锁核对来源，自录素材（同意只覆盖 E6）跳过并计数，不在任何锁里的素材直接拒绝，配置新增必填的 `material_locks`；E7 预筛要求两名标注员在 A/B 与能否交付上的 κ 都不低于 0.6（预注册第 5 节规则 4）；E5 的精确修改任务改为比较整份作品，请求没提到的改动（如速度、画布）记为违规，只改了指定参数但数值不对记为不通过；写入通道的 `trim_clip`、`remove`、`trim_words` 与 `remove_ranges` 让视觉图层像字幕一样跟着画面走：裁剪时平移、切分后改挂到所在的段、切点落在图层里时缩短并给出检查项，图层开头的画面被删时拒绝；`edit_apply` 用同一个 `edit_id` 重试时沿用第一次记录的基准版本，丢失响应后重试会重放回执，不再报 `EDIT_ID_INTENT_MISMATCH`；`undo_edit` 撤销改过备注（`notes`）的提交时，把撤回的备注键放进改动范围，不再被 `OUTSIDE_SCOPE: notes` 拒绝，三方冲突检查不变。批跑器 `run.py` 的 `--out` 先转成绝对路径再交给宿主；准备命令与宿主各在自己的进程组里运行，超时或结束后停掉整组，宿主留下的后台进程不会继续改工作目录，准备命令超时记为 `SETUP_TIMEOUT`。风格包编译算一条事件的持续时长时，取时间上紧跟的下一条同类触发，不再按编号顺序取。偏好库打不开或损坏时（SQLite 错误、读写失败），`Session.observe` 只记下 `PREFERENCE_STORE_UNAVAILABLE`，不再盖掉这次修改的结果。审查检查的 B0 字幕规则与中文排版按每条字幕实际显示的样子来查（`line_breaks` 换行与单条 `margin_v`），安全区逐条看边距。内容信号里两端单位不同的区间（“从1公斤降到800克”）各自保留单位，不再只留后一个。E6 准备的语音识别续跑只在识别结果就绪、输入绑定与当前素材和两份锁的哈希一致、转写文件未被改动时才沿用，否则把旧目录移到 `asr.failed-N` 重新识别。
- 工程评审 1.5 与 macOS 进程组（2026-12-20）：CI 新增 `runtime-python-versions`，在 Python 3.11、3.13 上跑与 3.12 相同的运行时测试（3.12 才有的标准输入问题说明只测一个版本不够）；运行时测试启用 pip 缓存并输出最慢的 25 项；多风格交换文件示例校验（`docs/multi-style/validate_examples.py`）进 CI；macOS 任务加跑进程通道与接点测试。批跑器停进程组时，macOS 在组里只剩僵尸进程（领头进程尚未回收）时回 EPERM 而不是 ESRCH，此前被当成运行崩溃，超时记成 `crash`（f212c17 的 macOS CI）；批跑器与 `owned_process` 现在都把 EPERM 当作进程组已结束，`test_a_group_of_zombies_counts_as_stopped` 模拟这一回答，在旧代码上失败。阶段 0 报告评审稿 [reports/stage-0.md](docs/architecture-v2/reports/stage-0.md)（R0.13）。
- PR #45 第四轮自动评审的 3 条意见（2026-12-21，均已核实并修复，每条有在旧代码上失败的测试）：E5 词级任务的判定比较整份作品，只有片段列表可以变；此前只比字幕、声音、备注、样式绑定、字幕样式与源，画布、帧率、视觉图层、调色等被改了照样判通过。写入通道按解析后的作品路径定位租约台账，经符号链接访问同一个作品时不再绕过别人持有的租约。Codex 插件不带 HTML 资源，也就没有组件模板：插件里不再提供组件目录 `style_components`（此前报 `ModuleNotFoundError: style_apply`），风格编辑操作在缺少 `runtime/style_apply.py` 或 `styles/facets` 时拒绝为 `STYLE_OPS_NOT_INSTALLED`；完整源码检出不受影响。
- PR #45 第五轮自动评审的 6 条意见（2026-12-21，均为 P2，已核实并修复，每条有在旧代码上失败的测试）：R0.7 与 E2 的判定器（E5 的局部修订任务也用它）在原有投影之外，把文档其余部分整份比较：画布、帧率、视觉图层、其他备注或分区有改动即算锁定违规（帧率按数值比较，`"25"` 与 25 是同一帧率，E5 同样处理）；风格计划的剪辑映射记下每段的源摘要，同一源编号换了媒体时计划判为过期（`STYLE_PLAN_STALE`）；E6 生成的 `arms.sh` 给路径加引号，目录含空格也能运行；B1-A 与其他组一起抽字母，`blind.json` 不再标出它；E7 只有一个类别时 kappa 记为未定义（此前记 1.0，答案全同也能放行预筛）；合规确认文件必须写明项目与确认日期，没写项目不再当作通配，豁免只在项目一致时生效。
- PR #45 第十四轮自动评审的 2 条意见（2026-12-21，均为 P2，已核实并修复，每条有在旧代码上失败的测试）：`trim_clip` 遇到在锚点片段之前起播（负偏移）的声音时，连只裁片尾也一律拒绝为“露出锚定内容”，现这类声音的起点落在前一段画面上，修剪不动它；从前面片段跨进被修剪片段的字幕与视觉图层，此前结尾不变，会盖到别的画面上，现按修剪后的时间线换算两端（结尾所在画面被裁掉时拒绝），与按区间删除共用同一套换算；起点正好落在删去部分开头时记为画面已删。
- PR #45 第十五轮自动评审的 2 条意见（2026-12-21，均为 P2，已核实并修复，每条有在旧代码上失败的测试）：按区间删除与词级删除切到后面的片段时，挂在前面未切片段上、跨进被切片段的字幕此前结尾不变，现与视觉图层一样按新时间线换算两端（被切处在字幕中间则缩短，开头画面被删则拒绝）；整段删除片段（`remove`）改走同一条切分路径，跨进被删片段的字幕与图层在它开始处结束，不再盖到前移的下一段上；从锚点之外起播的声音（负偏移等）其起点所在画面被切时随画面移动，被删则拒绝。E6 素材准备用相对输出目录（如 `build --out runs/e6`）时，作品库路径是相对的，`work_version` 以 ABSOLUTE_STORE_PATH_REQUIRED 拒绝且整批中止；现输出目录先解析为绝对路径。
- PR #45 第十六轮自动评审的 2 条意见（2026-12-21，均为 P2，已核实并修复，每条有在旧代码上失败的测试）：恢复被删的词（`restore_words`）时，挂在右段、在它之前起播（负偏移）的声音此前被加上两段的源差而推迟，修剪片段（`trim_clip`）时，挂在别的片段、起点落在被修剪片段上的声音此前不动；现声音与字幕、视觉图层走同一套换算，起点按新时间线留在原来的画面上（起点画面被裁掉时拒绝）。同类的插入（`insert`）与调换顺序（`reorder`）此前会让跨出锚点片段的字幕、图层或声音落到别的画面上，现改为拒绝（INSERT_SPLITS_ANCHORED / REORDER_SPLITS_ANCHORED）。时间线换算里，正好落在两段交界处的结尾归前一段。
- PR #45 第十七轮自动评审的 2 条意见（2026-12-21，均为 P2，已核实并修复，每条有在旧代码上失败的测试）：E5 判定器此前按源区间秒数相加计算成片时长，保留区间不是整帧时会与渲染结果不符（两段 5.01 秒和 3 秒渲染为整 8 秒，却判为 8.01 秒超限），现按渲染器的逐段取整帧计算；按区间或按词切分锚点片段时，起点在锚点片段结尾之后（落在下一段画面上）的声音此前被误拒，现与负偏移一样按新时间线换算起点。
- PR #45 第十八轮自动评审的 1 条意见（2026-12-21，P2，已核实并修复，有在旧代码上失败的测试）：内容信号把“售价一点五万元”读成 5 万元（中文小数带“万”时整段匹配失败，从“五万元”重新匹配），会编进数字大字组件显示错误金额；现中文小数可带“万”“亿”整段解析，匹配也不再从一个长数字的中间（“点”或数字之后）重新开始，读不全的记为未解析。同函数里口语金额“一万五”“三千五”此前读成 10005、3005，现按口语读作 15000、3500（“一万零五”仍是 10005）。
- PR #45 第十九轮自动评审的 3 条意见（2026-12-21，均为 P2，已核实并修复，各有在旧代码上失败的测试）：① 写入通道提交时的崩溃恢复只按候选哈希找已落盘的版本；两个 edit_id 对同一底版提出同样的修改时候选字节相同，后一个提交会把前一个写下的版本当成自己的，报“已提交、读回通过”，即使作品之后已被改走；现按完整的候选引用（路径在本次编辑自己的目录下，加哈希）匹配，别的编辑写的版本不算，版本冲突照常拒绝，丢弃时的读回也一样。② 删词、按源区间删除把一段拆成几段时，调色和色彩保护的显式目标仍只写原片段 ID，切口之后的部分悄悄失去调色；现目标随拆分扩到每个保留下来的部分，整段删掉的从目标里去掉（目标会因此变空时拒绝），恢复删词把两段并回时去掉被并掉的 ID，只有一边被调色时拒绝；回执记一条 color-targets 检查。③ 风格包编译只按源 ID 和时间映射素材画像的信号，不核对字节；E6 每条素材的源都叫 talk，别的录音的画像会把它的金额等断言排进当前作品；现画像与剪辑映射两边都知道字节哈希时必须一致，否则拒绝编译（PROFILE_SOURCE_MISMATCH）。
- PR #45 第二十轮自动评审的 1 条意见（2026-12-21，P2，已核实并修复，有在旧代码上失败的测试）：review_check 审 render_preview(edit_id=…) 出的候选预览时，字幕、排版与时长仍按作品头核对，候选把字幕边距设为 0 也拿到作品头的“安全区通过”。现按渲染绑定选文档：本会话的渲染与导出记下各自的 render-binding，别的会话的渲染从视频旁的 render-binding.json 找回；候选预览按它自己的候选文档核对（经哈希校验），当前版本的渲染按作品头，旧版本的渲染拒绝（RENDER_STALE），别的作品或被改过的视频拒绝；候选预览不能按发布核对（CANDIDATE_NOT_RELEASABLE）；结果里写明核对的是哪份文档（of）。不是本工具渲染的文件仍按作品头核对，并写明文档未绑定。
- Dependabot（工程评审 1.5，2026-12-22）：`.github/dependabot.yml` 每周检查 GitHub Actions 与 CI 的 Python 锁定，每类最多一个 PR，不自动合并。CI 的锁定版本从 `ci.yml` 移到 `.github/ci/runtime-requirements.txt`（引用 `runtime/requirements-analysis.txt`）和 `macos-requirements.txt`，升级 PR 因此用它提议的版本跑测试；`tests/packaging/test_ci_requirements.py` 守住这一点。
- R0.7 批跑修复（2026-12-22）：批跑器给宿主空的标准输入（原先传下自己的，`codex exec` 会等到超时）；用量记录新增 `mcp_tool_calls_failed`；`evals/prereg/R0.7.manifest.json` 给每次运行设 `EDITING_SKILL_WORK_ROOT` 并加 `--ephemeral`；预注册写明 Codex 无界面模式要单独放行 `run_operation`，空跑必须有一次它的成功调用。
- PR #45 第十三轮自动评审的 3 条意见（2026-12-21，均为 P2，已核实并修复，每条有在旧代码上失败的测试）：批跑器的通用宿主格式（`stdout-json`）此前只收整数，宿主报的小数金额 `total_cost_usd` 记成“未记录”，现金额按非负数读取、计数仍只收整数；E6 B1-A 每次运行的作品此前仍指向准备目录里的素材，分组工具以“在工作区之外”拒绝，渲染也依赖准备目录，现由清单的 `host.setup` 在运行目录里重建作品、素材改指副本，提示词换成新版本，绑定写到 `work-binding.json`；`restore_words` 恢复切口时，此前只改挂右侧片段上的字幕与图层，跨过切口的字幕结尾与图层长度停在切后的位置，现按切口前后的时间线换算两端，恢复后回到原来覆盖的画面。
- PR #45 第十二轮自动评审的 3 条意见（2026-12-21，均为 P2，已核实并修复，每条有在旧代码上失败的测试）：阶段 1 看板此前读批跑记录里从不存在的 `total_tokens`，token 统计永远是“未记录”，现按 `evals/harness/run.py` 实际写的输入与输出 token 相加，两项都有才计；“大约百分之十五左右”“百分之三十多”这类口语百分数此前丢掉约数修饰、按精确值排进数字冲击组件，现与数字写法一样标为约数并降低置信度；视觉图层跨到锚点之后的片段时，`trim_words` 与 `remove_ranges` 切掉后面片段里的内容此前不改图层长度，图层会盖到别的画面上，现把图层两端按新时间线换算，结尾仍落在原来的画面上。
- PR #45 第十一轮自动评审的 5 条意见（2026-12-21，均为 P2，已核实并修复，每条有在旧代码上失败的测试）：内容信号把“负百分之十五”这类口语百分数读成正数，现与数字写法一样保留符号；`trim_words` 与 `remove_ranges` 切开音频锚点片段时，在锚点之前起播（负偏移）的声音此前被挪到保留段开头，现保持原偏移；人工修改后再读 Work 时，偏好库损坏或被锁会让 `work_read` 整个失败，现只报告偏好库不可用、照常返回 Work；E7 干净片段缓存此前只看文件名，换了 `--seconds` 或素材重新下载后仍复用旧片段，现按源文件哈希、时间窗与编码参数绑定（旁挂 `.cut.json`）；冻结引用 `clips:c2,c1` 此前按书写顺序比较片段次序，现只用它挑出受保护片段，次序按头版本比较。
- PR #45 第十轮自动评审的 2 条意见（2026-12-21，均为 P2，已核实并修复，每条有在旧代码上失败的测试）：分组工具只对读取类和必须由调用方给出 `edit_id` 的写工具（`edit_commit`、`edit_discard`）标注 `idempotentHint`，不带 `edit_id` 的 `edit_apply` 等每次生成新编号，重试会重复写入（如再插一段），此前一律标为可安全重试；`trim_words` 与 `remove_ranges` 切开片段后，跨越多个保留段的字幕与视觉图层按渲染时逐段取整帧换算结尾，此前累加秒数，结尾会落在别的画面上。
- PR #45 第九轮自动评审的 3 条意见（2026-12-21，均为 P2，已核实并修复，每条有在旧代码上失败的测试）：R0.7 判定器（E2、E5 局部修订沿用）比较字幕时带上单条样式覆盖，比较音乐时带上淡入淡出包络，此前顺手改了某条字幕的字号或给音乐加淡入仍判通过；HTML 渲染器的可用性检查使用运行时实际交给 HyperFrames 的 FFmpeg/FFprobe（`EDITING_FFMPEG`、`EDITING_FFPROBE` 或 `Tools(...)`），不再要求 PATH 上另有一份，风格路由与 E6 准备随之传入同一套工具；`companion` 等保留呼吸的策略遇到比目标停顿更长的呼吸时整段保留、只删两侧静音并注明，此前会把整段呼吸删掉却报告已保留。
- PR #45 第八轮自动评审的 3 条意见（2026-12-21，均为 P2，已核实并修复，每条有在旧代码上失败的测试）：`trim_words` 与 `remove_ranges` 的接点证据按路径与摘要核对记录文件，文件不存在（`BOUNDARY_EVIDENCE_MISSING`）或已变化（`BOUNDARY_EVIDENCE_HASH_MISMATCH`）时拒绝，此前只看字段就报告通过；冻结的时长与片段位置同时按精确时间和渲染时的逐段取整帧比较，总秒数不变但取整后差一帧的恢复（如 `restore_version`）不再绕过冻结；E6 准备的 `observe` 只跳过与当前转写摘要一致的观察答案，转写重做后会重新询问，`build` 遇到过期答案只让该素材失败，不再中断整批。
- PR #45 第七轮自动评审的 4 条意见（2026-12-21，均为 P2，已核实并修复，每条有在旧代码上失败的测试）：同一修改的提交在前一次尚未结束时被重试（重叠的两次调用），输掉版本比对的一方先看候选是否已由另一方写入，写入了就按已提交处理，账本里已有的最终记录不再被“已拒绝”覆盖，两次调用都拿到同一新版本；风格计划的剪辑映射按渲染时的逐段取整帧计算输出位置，此前累加秒数，长作品后段的包装会错位；撤回自录同意时，`--derived` 各目录下以素材编号或 B1-A 任务名（`e6-b1a-<编号>`）命名的运行目录与任务单一并删除，仍提到该编号的汇总文件列在 `still_naming_it` 里待重新生成；`evals/materials/select.py` 改名为 `select_materials.py`，避免作为脚本运行时遮住标准库 `select`（`subprocess` 依赖它），并加测试禁止仓库内再出现与标准库同名的脚本。
- PR #45 第六轮自动评审的 4 条意见（2026-12-21，均为 P2，已核实并修复，每条有在旧代码上失败的测试）：改字幕文字时，绑定旧文字的手动换行随之取消（回到自动换行，其余单条样式保留），此前整条修改被拒（`CAPTION_BREAK_TEXT_CHANGED`）；作品摘要的片段位置与总时长按渲染时的逐段取整帧计算，此前直接累加秒数，与成片对不上，`review_check` 会误报时长；重试一次早已提交的修改（`REPLAYED`）不再把会话记住的版本退回旧版本；由回执派生的偏好事件编号带上作品编号，同一工作区两个作品用了相同 `edit_id` 时不再冲突。
- PR #45 第三轮自动评审的 5 条意见（2026-12-21，均已核实并修复，每条有在旧代码上失败的测试）：冻结片段除了比较片段记录，还比较它所引用源文件的 SHA-256。此前 `restore_version` 可以把同一 `source_id` 下的另一份媒体恢复进来，而 `frozen=['clips:c1']` 照样放行；现在报 `clips.c1.source`，只比摘要不比路径，搬动作品目录不受影响。E6 的 B1-P 在 `prepare.py` 建的作品上与作品头相同，此前一律作为预览候选渲染，被 `NO_CHANGE_TO_PREVIEW` 拒绝，整条素材跑不下去；现在与作品头相同的组直接渲染作品头，有改动的组仍走候选。`arms.py` 先把输出目录与作品库转成绝对路径，按文档写的相对 `--out` 也能跑。重新应用改过内容的风格计划时，沿用原编号的图层不再被读回要求“已删除”，不再误报 `COMMITTED_CONTRADICTED`。`restore_words` 合并两段时，挂在右段的视觉图层与字幕、声音一样改挂到合并后的片段并加上帧偏移，不再报 `OVERLAY_ANCHOR_MISSING`。
- PR #45 第二轮自动评审的 4 条意见（2026-12-20，均已核实并修复，每条有在旧代码上失败的测试）：内容信号保留负号，“零下5摄氏度”“负3%”“-15%”记为负值，数字之间的连字号（“5-10度”）仍是区间。E6 包组字幕与整屏组件部分重叠时只裁掉重叠部分，区间落在字幕条中间时分成两段，不足 0.3 秒的残段去掉；此前只让位整条落在区间内的字幕条，部分重叠的会压在整屏组件上。B1-P 定义随之升到 1.1.0，`arms.json` 新增 `clipped_captions`，E6 预注册同步改写（E6 尚未开跑，没有按 1.0.0 产生的数据）。E7 的 `labeler.csv` 内容题按每题一行给出题号与选项，`score.py` 直接读回填好的表；所填不在选项之内时记为缺参照、不记答错；模型请求的内容题附 `answer_format`。工具组的写操作在整个处理过程中绑定调用方的取消信号，写入通道的提议与提交都能收到；提交前再查一次，已取消时报 `CANCELLED_BEFORE_COMMIT`，作品不变，提议留待 `edit_commit`。此前已取消的 `edit_apply` 仍会提交。
- 合入 Codex 的四个草稿修复（#46–#49，2026-12-20）：它们与上一条的评审修复针对同一批问题，分别核对后合并，保留较稳妥的一方。#46 批跑器相对输出目录：本分支已有同样的修法，加入它经命令行运行的测试（同时核对记录里的工作目录保持相对路径）。#49 E7 两名标注员一致性：保留本分支较严的判定（κ 算不出时也不算可靠），加入它的两条测试。#48 二进制标准输入：采用它的非阻塞写入实现，取代本分支的阻塞线程写法。#47 E7 成对素材核准：素材锁核对之外再加人工核准清单 `approved_ab`（按素材编号登记实际交付文件的 SHA-256，复制时再核一次摘要，不符报 `E7_AB_DIGEST_MISMATCH`）；自录素材仍一律跳过，审批清单列了也不用。
- 评测执行方式（09 章 §六 决定，2026-12-08）：R0.7 预注册写明宿主（Mac 上 Codex 的 `exec --json`，专用 `CODEX_HOME`，开工前空跑核对入口 Skill、3 个工具与一次 `run_operation`）、E0 与三条停止条件；运行清单填好宿主命令，本机路径只放在未入库的 `*.local.json`（`.gitignore` 新增）。`evals/resources.md` §四 写定 E6 素材来源规则：同一机构不超过一半，按机构计；有硬字幕的不入选；补充渠道依次为长视频开头 60 秒与自录口播。批跑器 `run.py --hash-state <目录>` 不再要求 `--out`，与其 README 的写法一致。
- 修复 `audio-mix`（`work-render` 的混音步骤）截掉音轨结尾：复制的画面与被滤波的底声共用一个输入时，FFmpeg 6.1 会提前结束 AAC 编码，15 秒作品的混音少 88 毫秒，3 秒作品少 13 毫秒，`media-qc` 没有拦下。现在画面从同一文件的独立输入复制，混音覆盖全部画面时长。回归测试 `tests/runtime/test_audio_mix_tail.py`；在精品短剧带声预演作品的读回核对中发现（架构 v2.1 工作包 D0.6）。缺陷修复，不属于冻结破例。
- 架构 v2.1：[二次评审](docs/architecture-v2/07-second-review.md)与[逐周执行计划](docs/architecture-v2/08-execution-plan.md)；判定门工作特性的模拟脚本 `docs/architecture-v2/tools/gate_power.py`；Q1–Q8 已确认。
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
- v2 分组工具不再要求手设工作区（2026-12-22）：Codex 启动插件服务时所在目录是插件自身，桌面版也读不到 shell 变量，按原样启用后每个分组工具都会停在 `WORKSPACE_REQUIRED`。服务现在向宿主声明 `codex/sandbox-state-meta`，从每次调用附带的信息里取当前项目文件夹；`EDITING_SKILL_WORKSPACE` 仍优先。会话只读时，写入类分组工具以 `HOST_READ_ONLY` 拒绝：服务不在宿主的沙箱里，原先只读会话也能改作品。只影响 `composite` 与 `drilldown` 档，默认的 `atomic` 档不变。
- E2、E5 的宿主命令由占位改为可运行（`evals/harness/codex_host.py`）。E5 无卡组改用删去两张卡文件的配置目录，还有卡文件时拒绝启动；只隐藏 `guide_search` 时，仍能从 `list_skills` 给出的路径读到卡。批跑清单新增占位符 `{card}`。
- 装了 OpenCV 5 时，主体安全区的人脸检测以 `FACE_DETECTOR_UNAVAILABLE` 说明需要 4.x，不再抛内部错误（2026-12-23）。Dependabot 不再提议 numpy 2.5 及以上（需要 Python 3.12）与 OpenCV 5。
- CI 安装 FFmpeg 与中文字体时，每次下载限时 180 秒，超时换新连接续传，最多 4 次（`.github/ci/install-packages.sh`，2026-12-23）；此前遇到慢的软件源会用满 10 分钟而失败。

## v0.3.0-alpha.1 · 2026-09-28

- 将通用剪辑 Skill 库设为仓库顶层，纳入 34 个原子 Skill、16 条复杂工作流及可选 Agent 适配入口。
- 原 v0.2.0 影视解说项目并入 `workflows/raven-film-recap/douyin-film-recap/`；保留运行时代码、测试、Schema、安装器与 MIT 许可。
- 提供可选本地执行器与 MCP 桥接，以及共同来源时钟、音频处理、局部候选／采用／版本检查等当前源码改进。
- 新增面向用户的 README、接入与迁移说明、开发边界和宣传文案。
- 这是源码预览；不是全场景、真人用户链、编辑器兼容或全库效果验收。

旧版详细变化见[影视解说 Changelog](workflows/raven-film-recap/douyin-film-recap/CHANGELOG.md)。原 `v0.2.0` 标签和发行包保持不变。
