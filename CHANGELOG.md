# Changelog

## Unreleased

组件版本（含义见[构建与验证](docs/packaging.md#版本号的含义)）：runtime `0.17.0-dev`、MCP/插件 `0.1.0`、影视包 `0.3.0`。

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
- 计数与 macOS（09 章 R0.19、R0.20）：新增 `scripts/check_counts.py`，文档里紧跟数字的计数标记（如 `44<!--#materials.e6-units-->`）必须等于从注册表、素材登记与锁文件算出的值，`tests/packaging/test_counts.py` 在 CI 执行；`evals/materials/README.md` 增加带标记的“当前计数”。CI 新增 macOS 任务，用 Homebrew 的 FFmpeg 与 Noto Sans CJK SC 跑评测脚本相关测试。修复 R0.7 初态脚本在 macOS 上找不到字幕字体：原先只在 Linux 字体目录里找 `NotoSansCJK-Regular.ttc`，批跑器又给每次运行换了 HOME；现在也找 Homebrew 的 `NotoSansCJKsc-Regular.otf` 和账户真实家目录下的字体文件夹。
- 补测 10 个原子操作（09 章 R0.21）：注册表标为合成素材测过、但本仓库没有测试点名的 `sync-offset-measure`、`multicam-plan-compile`、`media-signal-scan`、`event-plan-compile`、`caption-coverage-check`、`cue-alignment-check`、`localization-plan-compile`、`audio-extract`、`audio-envelope`、`evidence-plan-compile`，在 `tests/runtime/test_operation_smoke.py` 各有一条经 `editing_runtime.run` 的合成素材用例和一次拒绝。`scripts/check_plugin_surface.py` 新增核对：标为合成素材测过的原子必须在 `tests/` 里被点名，在 CI 中执行。中英文 README 删去“其中 7 个还没有测试”的说明。
- E6 素材的来源规则落到脚本（09 章 R0.17、R0.18）：`evals/materials/select.py units` 跳过有硬字幕的单元，同一机构超过一半时，按名次靠后的不入选（按机构计）；核对表加硬字幕、台标、记者提问或资料画面三列，标 ok 的行必填；`shortlist --max-seconds` 放宽时长上限（补充渠道 ①），同一议程轨里不同讲题的演讲各算一条，题材排除补上几位领导人的名字与“专制”“政治”。登记重筛后新增 8 条长视频候选（名次 90–97）。按新规则，现有 44 个单元只剩 10 个，锁文件暂未重写，缺口与建议见 09 章 §八。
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

## v0.3.0-alpha.1 · 2026-09-28

- 将通用剪辑 Skill 库设为仓库顶层，纳入 34 个原子 Skill、16 条复杂工作流及可选 Agent 适配入口。
- 原 v0.2.0 影视解说项目并入 `workflows/raven-film-recap/douyin-film-recap/`；保留运行时代码、测试、Schema、安装器与 MIT 许可。
- 提供可选本地执行器与 MCP 桥接，以及共同来源时钟、音频处理、局部候选／采用／版本检查等当前源码改进。
- 新增面向用户的 README、接入与迁移说明、开发边界和宣传文案。
- 这是源码预览；不是全场景、真人用户链、编辑器兼容或全库效果验收。

旧版详细变化见[影视解说 Changelog](workflows/raven-film-recap/douyin-film-recap/CHANGELOG.md)。原 `v0.2.0` 标签和发行包保持不变。
