# 计划图合同 `plan-graph/1`（v3 编排层，第 3 批竖切，第 6 批调度，第 7 批判断与降级）

本合同属于 v3 编排层（`docs/architecture-v3/04-orchestration.md`、`05-acceptance.md`），与执行器、验收门一样只在源码仓库中使用，不随插件包分发，也不改变任何 Skill 或原子操作的合同。实现：`runtime/plan_check.py`（静态检查）、`runtime/plan_executor.py`（串行执行器，X4 的基线）、`runtime/scheduler.py`（并行调度器，第 6 批）、`runtime/memo_cache.py`（节点复用）、`runtime/render_reuse.py`（渲染采用，见 [render-reuse 合同](render-reuse-contract.md)）、`runtime/plan_material.py`（素材到选项、选项到文档的执行器节点）、`runtime/task_queue.py`（全局任务队列）、`runtime/acceptance.py`（A0–A6 与验收报告）、`harness/plan/compile.py`（模板编译器）。

## 计划字段

| 字段 | 含义 |
|---|---|
| `schema` | 固定 `plan-graph/1` |
| `trace_id` | 追踪 ID：任务记录、计划、每张回执、`trace.jsonl` 与验收报告共用 |
| `task_spec_sha256` | 任务单的 `fingerprint`（与报告 `task_spec_digest` 相同） |
| `template` | `fast-path/<操作>`、`local-revision`，或新建作品的 `speech-cleanup`、`highlights`、`captions`（第 6 批） |
| `delivery_mode` | 来自任务单：`ANALYZE`、`PLAN`、`EDITABLE`、`PRODUCE`、`REVISION` |
| `frozen_targets` | 冻结对象映射到本作品的 id：`clip_ids`、`caption_ids`、`audio_ids`、`tracks`；“除了画面以外都别动”冻结没点名的一切：全部字幕和音轨都列入，片段自带的声音由 `edit-propose` 的 `keep` 守住 |
| `frozen_notes` | 每个冻结对象是否映射成功；未映射的写明原因，不猜 |
| `budget`、`confirmations` | 付费节点需要预算与 `cf.paid-generation` 确认 |
| `assumptions`、`downgrades` | 编译器补的默认值与降级（例如没有固定时伸 helper 时显式选 `ffmpeg-atempo`） |
| `base` | 编译时读到的作品版本与文档摘要 |
| `delivery` | 只在候选计划里出现，值为 `candidate`（第 7 批）：同样的检查，但不采用到原作；缺省就是要交付成片 |
| `nodes` | 节点列表，见下 |

## 节点字段

| 字段 | 含义 |
|---|---|
| `id` | 计划内唯一，字母数字、`-`、`_` |
| `op` | 运行时操作，或执行器节点：`source-snapshot`、`edit-propose`、`locate`、`choose`、`select`、`acceptance-gate`、`resolve-scenario`；第 6 批的 `json-read`、`speech-options`、`speech-cut`、`highlight-options`、`highlight-cut`、`caption-options`、`document-assemble` |
| `kind` | `mechanical`、`judgment`（问代理或模型）、`gate`（验收门）、`commit`（写作品） |
| `effects` | 由操作本身决定，计划只能如实声明：`read`、`run-dir`、`work`、`paid` |
| `params` | 字面参数，原样进入请求 |
| `inputs` | `{"名字": {"ref": "节点.输出", "type": 类型}}`，运行时绑定上游输出 |
| `outputs` | `{"名字": {"from": 来源, "type": 类型}}` |
| `writes` | 写入范围：每个键是 id 列表，或 `{"ref": "节点.输出"}`（绑定定位结果） |
| `expect` | 只用于运行时操作：`{"输出名": 值}`。节点跑完后这些输出必须等于编译时的值，否则报 `PLAN_BASE_CHANGED`，后面的节点都不跑 |
| `after` | 只有顺序、没有数据的依赖（例如提交在 A3 门之后） |
| `role` | 渲染节点的 `preview` 或 `deliverable` |
| `gate`、`covers` | 门节点的门号与它覆盖的上游节点 |
| `intent` | 节点服务的任务单意图，报告据此判断意图是否完成 |
| `on_fail` | 只能是 `stop`：失败后其余节点记为 `NOT_RUN`。执行器不做的策略（重试、降级等）在静态检查时就拒绝（`PLAN_ON_FAIL_INVALID`） |

输出来源：`result`、`result.<路径>`、`artifact:<文件>`（文件引用）、`artifact-json:<文件>`（文件内容）、`artifact-glob:<模式>`（多个文件引用）。类型：`json`、`number`、`text`、`media-ref`、`file-ref`、`file-refs`、`work-state`、`work-version`、`work-document`、`work-candidate`、`revision-diff`、`execution-plan`、`choice`、`gate-result`。执行器在绑定时再按类型核对一次。

## 六项静态检查

计划有任何错误都不执行。错误统一为 `{check, node, code, message, fix}`。

操作和它的影响只从节点的 `op` 与 `params.action` 读出，所以 `params` 和 `inputs` 都不能再给出 `operation`，`inputs` 不能给出 `action`，也不能盖掉 `params` 里已有的字段（`PLAN_DISPATCH_REPLACED`）。执行器组好请求后再核对一次影响是否仍是声明的那种（`PLAN_EFFECT_CHANGED`）。

1. 交付模式：`ANALYZE`、`PLAN` 不含提交、付费或渲染；`EDITABLE` 不含 `deliverable` 渲染。渲染指产出给人看或听的画面与声音的操作（`runtime/plan_check.py` 的 `RENDER_OPS`，含预览、录屏聚焦、旁白合成与音频包络）；取证用的抽帧、抽音频不算。
2. 冻结目标：字面写入范围不得碰冻结 id；提交节点必须声明 `writes`。绑定型写入在运行时绑定后再查。
3. 类型流：每个输入指向上游已声明的同类型输出；绑定型写入也必须指向已声明输出，并计入依赖。
4. 单写者：所有提交节点在同一条依赖链上。
5. 付费：预算、确认、批量规则与幂等键齐全。
6. 门覆盖：每个写作品、付费或标为 `deliverable` 的节点（不论哪个操作）都有一个在它之后、`covers` 列出它的门。

## 执行与追踪

- 运行时操作经 `editing_runtime.run` 执行，回执带 `trace: {trace_id, node_id}`（嵌套运行同样带上）。
- 执行器节点写 `executor-node-receipt/1`，字段与运行时回执相同：开始、结束、耗时、工具调用、状态、结果、追踪。
- 改现有作品的计划在第一次读作品时核对版本与文档摘要（`read_work` 的 `expect` 等于计划的 `base`）。计划生成后作品又被改过，就停在这里：不提问、不渲染、不写入，要重新编译。片段位置和冻结目标都是按旧版本算出来的，不能套到新版本上。
- `json-read` 的 `about` 是这份 JSON 必须描述的媒体；逐字稿的 `source` 与它的内容哈希不一致时报 `TRANSCRIPT_OF_ANOTHER_SOURCE`。哈希一致而路径不同（视频和逐字稿一起搬过位置）时，读出的数据改用 `about` 的路径，逐字稿文件本身不改。
- 换素材时按文件名起素材 id（`m-<名字>`）；同一个 id 只给同一份内容，文件名撞上或全是中文时带上内容哈希。
- 一份计划只做一件事：任务单里还有这个模板不做的事（局部修订之外再提取音频、再出一个竖版），编译器报 `PLAN_SEVERAL_JOBS` 并问先做哪一件，不编出漏掉一半的计划。同一个分句里跟在明确操作后面的要求（“降低3dB并换成产品图”）也算；其中有改一段画面做不到的效果（淡入淡出、转场、加字幕、降噪……）时先问（`PLAN_EFFECT_UNSUPPORTED`）。
- 作品里已有变速片段时，基线、候选与成品的渲染用同一个明确选择的变速后端。
- 判断节点只把程序列出的选项交给代理；回答不在选项内即失败。判断记录写入 `plan-run.json` 与 `trace.jsonl`。
- 目录：`plan.json`、`trace.jsonl`、`plan-run.json`（`plan-run/1`：状态、失败节点、每节点记录、输出、判断、计数、墙钟时间）、`nodes/<id>/receipt.json`。

## 调度执行（第 6 批）

`scheduler.execute` 是批跑工具的默认执行器（X4 达标后切换）。它与串行执行器跑同一份计划、同一个节点执行函数，结论相同（有节点失败，计划就是失败），回执、追踪与验收报告的格式不变：

- **顺序**：节点在依赖（输入、绑定型写入、`after`、门的 `covers`）都完成后才提交给线程池；就绪节点按计划里的拓扑顺序提交。没有数据依赖的节点同时运行，例如局部修订的基线渲染与提议，A3 与 A5 两道门。
- **资源**：每个节点先向资源分配器要一个槽：`media`（渲染、抽帧等，默认 max(2, 核数 // 2)）、`light`（8）、`model`（判断，2）、`write:<作品库>`（每个作品库 1 个）。同类内按优先级 `fast` > `interactive` > `batch`，同级先到先得；槽只占一个节点，长任务在节点之间让出。
- **检查点与续跑**：每个节点结束写 `run-state.sqlite`（`synchronous=FULL`）：状态、输出、判断、回执路径。`resume=True` 时恢复已完成节点的输出与判断（判断不重问），重跑中断的节点，第 n 次尝试的回执写在 `nodes/<id>~<n>/`。已恢复的输出指向的文件变了，就让它和它的下游一起重跑；若受影响的是已经写过作品的节点，停下报 `RESUME_OUTPUT_CHANGED_AFTER_WRITE`，不重写。还没写下第一个检查点就中断的，核对 `plan.json` 是同一份计划后从头跑；文件夹里是别的计划或别的文件时报 `RESUME_PLAN_MISMATCH`，什么都不动。
- **中断的写入**：按读回判定，不盲目重做。认定已经写过的，记为 `RECOVERED_FROM_READBACK`（`recovered-commit-receipt/1`），不再写；重复写入因此为 0。
  - `commit`：作品头仍是基线就正常提交；作品头恰好是基线的下一个版本、父版本是基线、文档指纹等于候选，算已提交；其他情况报 `COMMIT_OUTCOME_CONFLICT` 并停下。
  - `init`：作品库文件不存在就正常创建；库里只有一个 `init` 版本，且作品编号与文档指纹都与请求一致，算已创建；其他情况报 `INIT_OUTCOME_CONFLICT`，读不出来（例如创建到一半的空文件）报 `INIT_READBACK_FAILED`，都停下，不删除也不覆盖那个文件。
  - 其他写操作没有读回规则，报 `WRITE_OUTCOME_UNKNOWN` 并停下。
- `plan-run.json` 增加 `counts.reused`（`memo`、`render`、`recovered`）、`counts.restored` 与 `scheduler`（种类、优先级、各类槽数、会话序号、复用索引）；`trace.jsonl` 的节点事件带资源类与排队秒数，续跑写 `plan-resumed`。验收报告的 `cost.cache_hits` 是各次运行 `memo` 与 `render` 之和；`recovered` 是认定已经写过的，不算复用。

## 复用

复用按类别决定（`memo_cache.policy`），不按运行决定：

| 类别 | 节点 | 复用规则 |
| --- | --- | --- |
| produce | `media-inspect`、`frame-extract`、`audio-extract`、`color-lut-apply`、`timeline-patch`、`timeline-revise`、`speech-plan-compile`、`edit-propose` 与第 6 批的纯计算节点 | 键完全相同才复用：操作、参数与输入（运行目录内的路径换成 `@run`）、文件引用的哈希、运行时文件指纹与工具身份（`memo-key/1`） |
| render | `work-render` | 只按渲染采用规则（文档签名） |
| observe | `source-snapshot`、作品读取、`json-read` | 从不复用 |
| verify | 验收门 | 从不复用：门每次都运行，QA 从不继承 |
| decide | 判断节点 | 跨运行从不复用；同一运行续跑时从检查点恢复 |
| write | 写作品、付费 | 从不复用；单写者 + 读回恢复 |

命中时复用前先核对来源回执的哈希与每个产物的大小和哈希，写 `cached-node-receipt/1`（`execution: REUSED_VERIFIED_NOT_EXECUTED`，`cache` 块记来源回执、来源追踪、核对过的输入与产物；`tools` 是本次的 `doctor()`）。产物里嵌套回执、产物或结果的文字里写着这次运行目录内的路径（自己的，或别的节点做出来的文件）、结果指向缺失文件的节点不登记：产物是原样复制的，里面的路径不会改到新的运行目录。结果里整条就是路径的会改过去，不受影响。输入文件只给了路径、没给哈希时既不查也不登记，照常执行，原因记在节点的 `memo_declined`。复用的结果同样要过 `expect`。

## 新建作品的模板（第 6 批）

`speech-cleanup`、`highlights`、`captions` 在一个 `select` 判断两侧各放一个机械步骤：`speech-options`／`highlight-options`／`caption-options` 列出素材提供的选项（句子、信号事件、字幕位置），代理按 id 挑选（回答必须是不重复、在选项内、数量在 `min`–`max` 之间的 id，结果按选项顺序排列，不改变素材顺序），`speech-cut`（再经 `speech-plan-compile`）／`highlight-cut`／`document-assemble` 用选中的项生成文档。语气词和重说按说了什么来认，词前后的空格、标点、大小写和怎么拆词都不影响。规则推出的“建议保留”与 A5 用的 `must_keep`、`expected_text` 来自选项节点，不来自判断；判断漏选，A5 就失败。高光逐帧扫描整段素材，`max_rows` 按素材的帧数给；超过 50 万帧时先问（`PLAN_MATERIAL_TOO_LONG`）。高光的 A5 要求选中的时刻都在成片里；原话说“都要”“每个”时，它说的那一类里没选的也算漏（选项节点的 `required`，连续的白画面算一次闪光，只要求它开始的那一刻）；几次合成一处时，那一段放长到装得下它们，其余各段平分剩下的时长，总时长不够就报 `HIGHLIGHT_REQUIRED_MOMENTS_DO_NOT_FIT` 并写明至少要几秒。原话说“不要”的那一类（`unwanted`）不算高光，只有这一类的时刻不列为选项；“不要”说的是什么读不准时，编译器报 `PLAN_MOMENTS_UNCLEAR` 并提问。原话点名了哪类时刻（欢呼或闪光），只算那一类，取段也从那一类的峰值算起；一处高光比自己那一段还长时，只要求装得下的部分。口播精剪的 A5 按固定规则核对：语气词、停顿和重说的前几遍以外都要留下，所以原话要按内容挑句子（“只保留最后一句”）、限定时长、保留停顿或只留一部分语气词时，编译器先问（`PLAN_SPEECH_RULE_ONLY`），不去渲染一个必然不通过的结果；原话说语气词或重说的前几遍要留（“语气词都保留”）时照样能做，选句不能再删它们。高光每个时刻一段、除上面放长的以外长度相等、总长等于目标；时刻挨得比一段还近时接成一段，同一段素材不用两次，也不越过素材结尾。加字幕时画面只含整帧，字幕不晚于画面结束。新作品只在本次运行的目录里初始化（`init` 写入范围绑定到 `assemble` 的 id），随后渲染、读回，A2、A3、A5、A4 都在写入之后核对。编译器只从原话、素材与探测取参数（目标时长、字幕字体、顶部标题区），缺了就追问（`PLAN_DURATION_REQUIRED`、`PLAN_FONT_REQUIRED`、`PLAN_TRANSCRIPT_REQUIRED`、`PLAN_TEMPLATE_AMBIGUOUS`），并把每条默认写进 `assumptions`。成片的尺寸和帧率照素材；素材的宽高是奇数、边长超过 8192 或每秒超过 120 帧时渲染不了，就取最近的能渲染的值（奇数边裁掉一行或一列，不加黑边；240 帧取 120），写进 `assumptions`（`output_size`、`output_fps`）；读不出帧率或不到每秒 1 帧的先问（`PLAN_MATERIAL_UNREADABLE`）。

## 全局任务队列（第 6 批）

`task_queue.TaskQueue` 把多个计划放进一个 SQLite 队列（`task-queue/1`，与批量队列同样的 `flock` 锁，一次只有一个运行者，`QUEUE_BUSY`）。任务按优先级、再按提交顺序开始，开始后共用一个资源分配器逐节点竞争；运行者死掉时还在 `RUNNING` 的任务，下次运行队列时从运行目录的检查点续跑。

## 判断节点的合同（第 7 批）

`runtime/judgments.py` 是唯一一份规则，脚本化代理与模型都用它：`options` 由程序列出可选项，`validate` 接受或拒绝答案。

| 操作 | 程序给出 | 回答 |
|---|---|---|
| `locate` | 作品的片段、字幕与音轨 | `{clip_ids, caption_ids, audio_ids}` |
| `choose` | 已定位的目标与任务给出的素材 | `{edits: [{clip_id \| caption_id \| audio_id, set: {...}}]}` |
| `select` | 带 id 的选项列表 | `{ids: [...]}`，数量在 `min` 与 `max` 之间 |

- 拒绝带错误码与一句“怎么改”。执行器对任何回答者都再核对一次；由模型回答时，`harness/models/judge.py` 先核对，把这句话连同原题发回去重答，不让计划直接失败。
- 重试分两份独立的次数：格式不对（没有 JSON、缺字段、编造 id）与答案不对（与原话矛盾），每份的上限都是档位旋钮 K6 的 `retries`。只纠正格式的重试用低思考强度（K13）。
- `locate` 的选项按成片里的时间排列，与锚在哪个片段无关：字幕带 `position`（主要出现在第几段）、`from_seconds` 与 `to_seconds`，“第一句字幕”指最先出现的那句；音轨带 `positions`（在哪几段响）与 `role`。`role` 依次看音轨 id、文件名和所在文件夹，是 `music`、`voice` 或空；原话要改音乐时，`voice` 的音轨不会被当成音乐，只剩它时就问。
- 换素材时，“最后 2 秒”“结尾”指素材的最末尾，“后面的部分”只要求在后半段里。
- 模型的答案还要与原话核对，结论是“相符”“矛盾”或“看不出来”。矛盾在任何档位都不采用。“看不出来”按 K6 的 `corroborate` 处理：`target`（T1、T2）只在 `locate` 上不采用，也就是原话看不出要改哪里时先问；`required`（T3）除选场景外都不采用；`contradiction` 照常采用，目前没有档位用它。一句话对几段各有要求时（“第二段升3dB，第三段再小一点”），每一段只和说它的那部分原话核对，给模型的选项也逐段计算；对不上哪一段要改多少，或同一段说了两个要求（“降3dB然后升6dB”）时，整句算“看不出来”。不采用时先投票或升级，仍不行就走降级阶梯。核对的是原话，所以升级到更强的模型也不会让“看不出要改哪里”变成可以采用，只是把它的猜测当作提议给用户看。`locate` 与 `select` 的答案一律按选项的顺序排好、每个只留一次，所以换了顺序的同一批选择算同一票。
- 模型从不收到选项以外的 id，也不会替用户补空：没有可用答案时抛出 `NoAnswer`，附上它最好的提议，由调用方交付低一级的结果。

## 降级阶梯（第 7 批）

实现：`harness/plan/deliver.py`。

```text
成片 → 未采用到原作的候选 → 可编辑计划 → 文字方案 → 分析
```

- **何时降级**：判断节点没有可用答案；选出来的内容编不成成片或没通过 A2、A3、A5；或者档位旋钮 K10 不允许这个模板直接交付成片（T3 只允许 `registry/harness-tiers.json` 里 `t3_safe` 列出的模板；备用模型作答时按备用模型的档位算）。工具坏了、提交失败属于故障，仍是 `FAILED`，不算降级。
- **候选**：编译成 `delivery: candidate` 的计划，经过同样的门。局部修订停在提交之前，末尾用 A4 的 `work-unchanged` 检查读回原作，确认版本没有变；新建作品写进单独的文件夹。改哪里都无法从原话核对出来时不渲染候选。
- **可编辑计划** `editable-plan/1`：检查过的计划、它的模板、空着的判断及其选项、已有的提议；补上答案后 `resume` 继续执行。空着的是“改哪里”、模型的提议又不与原话矛盾时，交付说明把提议写成一句可以直接回答的话：“待你确认：要改的是第 2 段画面，对吗？”。
- **用户确认后由模型做完**：`resume` 带上 `ModelJudge` 时，用户的回答只用在计划停下的那一处，其余判断由模型按自己的规则作答，K10 照样生效；判断记录的 `by` 分别写明是用户还是哪个模型。用户换掉了一处已有的答案时，靠它提问的后续判断重新作答（没带模型就列进 `EDITABLE_PLAN_STILL_OPEN`），除非用户把那几处也一起给了。用户没有回答到停下的那一处报 `EDITABLE_PLAN_STILL_OPEN`，计划没写模板报 `EDITABLE_PLAN_TEMPLATE_UNKNOWN`。
- **文字方案与分析**：已经理解的内容、缺什么、要回答的那个问题。
- 每一级都写明原因与怎样拿到成片；报告状态是 `DOWNGRADED`，不会写成完成。

## 局部修订模板的约束

`edit-propose` 只应用代理给出的明确改动，不做决定：改动必须落在定位结果内（`EDIT_OUTSIDE_AUTHORIZED_TARGETS`），`same-length` 策略下片段时长不变（`EDIT_LENGTH_CHANGED`；允许一微秒以内的误差，因为 29.97 帧的片段长度写成小数除不尽，但输出帧数必须一样），素材只能取任务给出的（`EDIT_MATERIAL_UNKNOWN`）。改动使哪些字幕、音轨、叠加画面和调色层压在另一段源内容上，由 `work_ops.review_needed` 算出并写进复核范围（运行时 `*_REVIEW_SCOPE_REQUIRED` 的要求，两边用同一个函数）；复核范围不等于允许改动，A3 仍按实际差异核对。换进来的素材压在调色层下时，只有文件自带的色彩标记齐全才自动声明它的色彩空间，否则停在 `WORK_COLOR_INPUT_DECLARATION_REQUIRED`。

单段变速会让后面的片段在整片里提前或推后，而字幕、音轨和叠加画面保持自己的时间。编译器把时间没有跟着变的这些列在交付说明的 `timing` 一项里；其中有的会超出片尾、或两条字幕会叠在一起时先问（`PLAN_RUNS_PAST_THE_END`）；作品绑定了画面与解说依据时也先问（`PLAN_EVIDENCE_REVIEW_REQUIRED`）。A3 比较没被改动的片段时，避开相对它移动过的字幕、音轨和叠加画面所在的时间，其余部分照常比较，并在 `moved_over` 里写明避开了哪些；片段长度任何时候都要一致。

原话要求片段里的某样东西不动时，`edit-propose` 的 `keep` 写明是哪一样，改动碰到它就拒绝（`EDIT_CHANGES_KEPT`）：`sound` 是片段自带的声音和音量，`picture` 是画面和速度，`recording` 是用哪段素材（“保留原声”仍可调音量）。片段的画面和声音来自同一个素材，换素材会一起换掉，所以原话要换画面又要留住声音时，编译器先问（`PLAN_CONTRADICTS_FREEZE`）。作品有单独的旁白轨时，“人声别动”冻结的是那条音轨。“除了画面以外都别动”等于没点名的都不动，单步改动同样按这些核对：给带原声的片段变速会连声音一起变，所以先问；已静音的片段除外。

原话点名位置不动时（“结尾别动”“第三段别动”“除了结尾以外都别动”），那些片段、锚在片段上或在其间出现的字幕，以及在其间响起的音轨都进 `frozen_targets`；要改的地方正好在里面，编译器先问（`PLAN_CONTRADICTS_FREEZE`）。“开头”指第一段，“前半段”按时长算；一次修改会动到整个片段，所以跨着前后两半的片段只要有一半不许动，就先问。只许改的位置作品里没有时（只有三段却说“除了第九段以外都别动”），全部算不动；“前面别动”指要改的地方之前：这一轮由 A3 核对目标之外的每一段，之后的轮次里那几段算不动的片段。“前半”“后半”按成片的整帧时间分，和渲染时切片段的方式一致。

新建作品的三个模板和套 LUT 没有作品可以比对，A3 只核对源文件，所以原话的限制在编译时就检查：它们都处理整条素材，点名某一处不动时先问；口播精剪和剪高光会把画面和声音一起剪短，“除了声音以外都别动”“只剪声音”先问，口播精剪遇到“画面别动”“声音别动”也先问（“音量别动”不算，音量本来就不变）；加字幕遇到“字幕别动”、套 LUT 遇到“画面别动”“调色别动”先问。剪高光时说“画面别动”，按只挑选、不做别的改动理解，写进 `assumptions`；素材里混着的音乐分不开，“音乐别动”也写明会跟着一起剪。

这三个模板只读得懂原话的一部分（总长、要哪些时刻、字幕样式），其余按默认做法处理，后面的判断和关卡都发现不了漏读。所以编译器在模板编好后再把原话核对一遍（`harness/plan/beyond.py`）：每个数字都要有出处，否则先问；说到只用素材的一部分（“只要10秒到20秒之间的”“只给前10秒加”），或者已知这个模板不做的事（改画幅、配乐、转场、降噪、背景框等），报 `PLAN_BEYOND_TEMPLATE` 并引用那几个字；没有对应做法的其他分句（“节奏紧一点”）写进 `assumptions` 的 `unread`。套 LUT、抽帧和提取音频是单步操作，用同一份核对：套 LUT 说了范围、遍数或看不出多强（“淡淡地套上”），抽帧要 jpg、方图或黑白，提取音频要 mp3、单边声道或只要人声，都先问。数字按整个来读：负的强度报 `PLAN_VALUE_OUT_OF_RANGE`，“1e-1”是 10%，“1/2”“1.5成”这类读不全的先问。说了不要的值不会被采用：插值方式只有三线性和四面体两种，不要其中一种就用另一种；强度和字号只说了不要哪个时先问。已知这些事靠词表，词表外的说法只会出现在 `unread` 里，不会提问。

字幕样式按原话：字号、一种颜色（色名按固定色值，写了 `#RRGGBB` 就用它）、黑色描边的宽度（“不要描边”是 0，没说宽度时按字号估计）。字号变大时每行字数跟着减少；画面放不下的值报 `PLAN_VALUE_OUT_OF_RANGE`。同一项说了两个值先问。

逐字稿的词按所用语言拼成文字（`runtime/word_text.py`）：英文等用空格分词的语言补上词间空格，稿子自带空格的不重复加，中文、日文、泰文不加。每行字数和阅读速度按全角字数算，两个字母或数字算一个字；字幕模板和 A5 用同一种算法。

对话里前面说过的位置一直有效。任务单 `session.fixed_places` 按先后列出每次的原话，编译器照这个顺序对着作品的片段读；说“第三段可以动了”“都可以动了”就放开。“别动”“可以动了”和要改哪几段用同一种读法（`harness/intent/places.py`）：“最后两段别动”“第二段之后的都别动”“除了前两段都别动”“除了第二段，都别动”“字幕和第三段都别动”“开头和第三段都别动”都算数；一句里说了几处，每一处都算（“第二段前面都别动，前半段别动”）。“选中的片段别动”这种看不出是哪几段的，编译器先问（`PLAN_FIXED_PLACE_UNCLEAR`），不当成没说过。要改的地方是前面说过别动的，问题里会写明说哪句话可以放开；只答“可以动了”，放开的就是刚才那句要改的地方。中间整条重做过，编号可能对不上，编译器先问现在是第几段（`PLAN_FIXED_PLACE_MOVED`）。几轮都说过“除了…以外都别动”时，只有每一轮都放行的才能改；这一轮放行、前面没放行的，按前面说过别动处理，先问再改。

对话里的数值是相对基线版本的总量。任务单 `session.applied` 写明作品已经包含多少（一轮有几处改动时按任务编号分开写，如 `i2.gain_db`），单步改动只补差额；直接设定的音量（`gain_to_db`）不是增减量，“再小声一点”从设定的值接着调，写回的仍是设定值。`session.base_is_older` 表示基线之后还有别的改动，这时编译器先问（`PLAN_BASE_NOT_CURRENT`），不在最新版上直接改。

原话点名从第几版改起时（“在第 1 版基础上”），任务单 `session.base_version` 记下这个编号，以及这次对话有没有交付过它（`known`）。编译器拿编号对作品自己的历史：就是当前版本，或后来已经恢复到那一版的，照常编译；是更早的一版就问（`PLAN_BASE_NOT_CURRENT`）；历史里没有这一版，或作品没给出历史、对话也没交付过它，也先问（`PLAN_BASE_UNKNOWN`），不当成没说过。回答“直接在现在这一版上改”，沿用刚才那句的改动；回答“先恢复到那一版”，这一轮只恢复版本，改动恢复好再说一遍。

整句只说恢复版本时，任务单给出一个 `work-version` 单步，`params.version` 是编号，或 `previous`：当前版本的前一版（“恢复到上一版”“撤回刚才的修改”），具体编号由执行的 Agent 从作品历史里读。刚才那个要求还没有执行就说撤回，只取消那个要求，不动作品。只恢复其中一部分（“第一段恢复到第 2 版的音量”）不算恢复版本。恢复版本没有计划模板，由 Agent 按 [work-version](../atomic/work-version/SKILL.md) 执行。

已有作品时，省略的话先补全再读（`harness/intent/in_full.py`）：“第三段旁白和音乐都降3dB”按“第三段旁白降3dB，第三段音乐降3dB”读，“第二段降3dB，第三段也一样”按“第二段降3dB，第三段降3dB”读，“原声降3dB，第一段别动”按“除了第一段，原声降3dB”读，“第二段降6dB，第三段小一点”按“第二段降6dB，第三段声音小一点”读（其余改动都只调整段音量、没点名哪种声音时才这样补）；任务单的 `query` 仍是原话，`normalized` 是补全后的。补全后每一处都是说得清的音量或速度改动才算数，否则维持原样。补上的那一处自己说了往哪边改（“第三段也加速”）时，方向另记在 `segment.way`，和现状不符就先问。

单步改动（`fast-path/timeline-patch`）可以一次改几段，也可以每段各改各的（“第一段降3dB，第二段降6dB”）。改哪几段由 `harness/intent/places.py` 读：并列、范围、“前两段”“每段”“除了第二段”“其他段”“第二段之后的”“第二段的下一段”。“每段”“片段都”“前两段”前面只要有没认出的限定（“选中的”“有人说话的”“太吵的”），就当作没说清是哪几段来问，不当成全部。任务单里只有一段时 `segment` 写 `index`；多段时 `index` 为空，写 `places`（`[[起, 止], …]`，负数从后往前数）和 `but`（为真表示这些以外的各段）。改完后说“第三段也一样”，旁边的“音乐别动”“先给方案”照样算数；会话知道同样的改动哪些段已经做过、光看编号又分不清是不是同一段时（“第三段”和“最后一段”），`segment` 带 `had`，列出做过的段，编译器对着作品把它们除外。说的是旁白时另带 `had_own`，列出片段自带的声音做过同样改动的段：上面有单独的旁白就照改，没有就除外，全都除外时问 `PLAN_ALREADY_CHANGED`。这些记录只用在同一种声音上。原话说的是“原声”时 `segment` 带 `own`，指片段自带的声音；一句话改几处时，每一处只看说它的那部分原话，“第一段原声降3dB，第三段人声降6dB”不会把第三段的“人声”也当成原声。

编号旁边还有读不懂的话，`segment` 带上原话 `unread`，编译器先问（`PLAN_SEGMENT_UNCLEAR`），不拿编号当答案：“第二段最后1秒降3dB”说的是一段里的一部分，“和第二段一样降3dB”说的不是第二段。点到的段作品里没有时问 `PLAN_SEGMENT_NOT_FOUND`，“第三段也一样”点到的段刚才都改过时问 `PLAN_ALREADY_CHANGED`，上一次是“第二段音量设为-6dB”、这次说“第三段也升”，而照着设会变小时问 `PLAN_OTHER_WAY`（速度也一样：“第三段也加速”而照着改会变慢），同一段的同一项说了两个值时问 `PLAN_TWO_VALUES`。几处改动编进同一个 `patch` 节点，节点的 `intent` 这时是任务编号的列表，验收报告逐项判断是否完成。

单步改动（`fast-path/timeline-patch`）点名音乐时改音乐轨，不改片段自带的声音：那条音乐只在这一段里响，就把改动写进 `edit-propose` 的 `edits` 参数，写入范围只有这条音轨。做不到只改它时先问：音乐还在别的段落响（`PLAN_MUSIC_REACHES_FURTHER`）、没有单独的音乐轨（`PLAN_MUSIC_NOT_SEPARATE`）、有几条（`PLAN_MUSIC_AMBIGUOUS`）、人声可能指另一条音轨（`PLAN_VOICE_AMBIGUOUS`）、要改的正是原话说不动的（`PLAN_CONTRADICTS_FREEZE`）、对字幕或音乐变速（`PLAN_TARGET_NOT_A_CLIP`）、只要人声或声音变速而画面不变（`PLAN_SOUND_SPEED_NOT_SEPARATE`）、只要画面变速而自带的声音不变（`PLAN_PICTURE_SPEED_NOT_SEPARATE`，片段已静音时不问）。原话只说“画面”、没说“只”的，整段变速，并在 `assumptions` 里写明声音也一起变（`sound_speed`）。局部修订也按这条规则：只要画面换素材或挪位置而留下原声的先问（`PLAN_PICTURE_SOURCE_NOT_SEPARATE`），只说“画面换成…”的记 `sound_source`。速度超出 0.5–2 倍、增益超出 -120–24 dB 时也先问（`PLAN_VALUE_OUT_OF_RANGE`）；“再快一点”最多走到 2 倍速，已经到头就直接问要改成多少。按编号说不动的音轨（“音轨 bed 别动”）记在任务单的 `frozen_tracks`：整体改动绕开它，点名要改它时问 `PLAN_CONTRADICTS_FREEZE`，编号作品里没有时问 `PLAN_TRACK_NOT_FOUND`。

已有作品时，改音量而没说哪一段，改的是整条声音：`segment` 写 `whole: true`，`track` 是哪一种声音，`own` 区分原声（真）和旁白、配音、解说（假）。“背景音乐降3dB”改全部音乐轨，“原声降3dB”改每段自带的声音，“旁白降3dB”改旁白轨，“整体降3dB”“声音小一点”全部一起改；“除了音乐，其他声音降3dB”多写一项 `without`，说明哪种声音除外。原话或前面几轮说不动的声音不在其中，留下了哪几条写进 `assumptions`。不动的是哪种人声记在任务单的 `voices` 里：`own` 是片段自带的原声，`over` 是另加的旁白，`any` 是“人声”。“人声”在有旁白轨的作品里指旁白；前面几轮说的“人声别动”两种都算，免得漏掉保护。作品里没有旁白轨时，“旁白别动”保护原声。没说多少的“小一点”“大声一点”按 3 dB 算并写明，整句有别的读不懂的话就不这样算；“声音有点小”“音乐小了一点”是在说现状，不当成要调小。先问的情形：人声既可能是原声又可能是别的音轨，或说了旁白而作品里没有旁白轨（`PLAN_VOICE_AMBIGUOUS`）、旁白不只在点名的段里响（`PLAN_VOICE_REACHES_FURTHER`）、要改的各处现在音量不一样却要全部设成同一个值（`PLAN_LEVELS_DIFFER`，说好不动的那几条不参与比较）、作品里没有这句话要改的声音（`PLAN_NOTHING_TO_HEAR`）。按编号说的音轨（“音轨 music-a 降3dB”）写 `audio_id`；作品里没有这一条（`PLAN_TRACK_NOT_FOUND`），或它不只在点名的段里响（`PLAN_TRACK_REACHES_FURTHER`）时先问。编号本身会被读成别的意思时（“旁白-第二段”“bed-10s”），会话补进原话的是拼成字母的写法（“音轨 id_…”，`rules.track_named`），任务单里的 `audio_id` 仍是原来的编号；用户直接说“音轨 旁白”时，`audio_id` 写“旁白”：作品里正好有这个编号时指的就是这一条，没有时按这种声音处理（`rules.of_a_kind`）。

编译器提问时抛出的 `CompileError` 除了 `code` 和 `question`，还带 `answers`：这个问题可能得到的短回答，以及每种回答是什么意思（`yes` 是“可以”，`anyway` 也是“可以”，但这个问题只接受同意或另给数值，`value` 表示只接受数值，`together` 是“整段一起改”，`both` 是“都改”，`of` 是答“可以”时能顺带重复的声音，`tracks` 按编号列出问题里的音轨，其余是问题里出现的词，如“原声”“第1条”。编号是用户起的，可以是任何词：音轨就叫 `both` 或“原声”时，只答这个词分不清指什么，会再问一遍，答“音轨 both”“第一条”就是它；只提到一条音轨时，“音轨”指它，“旁白”“音乐”只有它确实是或可能是这种声音时才指它）。调用方把它交给 `Session.asked(exc)`，用户下一句只答“可以”“原声”时，会话把答案补进刚才那句话重新编译（`harness/intent/answers.py`），前面说过不动的继续生效，答话里说的“原声不动，改音轨”也从此生效。答得读不懂时（“后一个”），会话把原来的问题再问一遍，下一句仍可以回答它。没有交给它时，点名段落、声音或数值的回答仍接得住，“可以”不算数。任务单是 `PLAN` 时编译器报 `PLAN_NOTHING_TO_RENDER`，这不是提问：把方案给用户看，用户说“可以”“就这么改”以后，会话给出同一项改动的可执行任务单。计划执行成功后要调用 `Session.delivered()`，“第三段也一样”“其他段也一样”才知道上一次改了什么、哪些段已经改过。这不只看最近一次：中间改过别的声音，之前同样改过的声音仍算改过。上一次改的是整条声音时，片段里的同一种声音算已经改过；改的是整条音乐或旁白时，“第三段也一样”先问要不要改这一段的原声。

套 LUT（`fast-path/color-lut-apply`）的 `input_color` 照素材自己的标记填写：`iec61966-2-1` 是 `srgb-sdr`，`pc` 是全范围。素材没标的几项按 BT.709 有限范围补上，写进 `assumptions` 并注明缺了哪几项；标的是别的色域、矩阵或传递特性（BT.2020、PQ、HLG、BT.601），编译器报 `PLAN_COLOR_UNSUPPORTED` 并提问，不编出执行时必被拒绝的计划。原话说的强度写进 `strength`（“50%”“0.5”“七成五”“一半”都认，100% 时不写这一项），“三线性”“四面体”写进 `interpolation`；强度不在 0% 到 100% 之间报 `PLAN_VALUE_OUT_OF_RANGE`，说了两个强度或只说“降低 30%”不猜。画面本身套不了 LUT 时（像素格式、奇数尺寸、旋转标记、帧率不固定或超过 120），报 `PLAN_LUT_SOURCE_UNSUPPORTED`；判断用的是 `runtime/color_ops.py` 执行时的同一组函数。抽帧和提取音频的时间超出素材长度，报 `PLAN_TIME_OUT_OF_RANGE`；提取音频的采样率不在执行时接受的几种里（`runtime/media_ops.py` 的 `EXTRACT_SAMPLE_RATES`），报 `PLAN_VALUE_OUT_OF_RANGE` 并列出可选的值。要解码才知道的（声音实际从哪里开始、到哪里结束，画面时钟是否从 0 开始）仍由执行步骤检查。

用哪个素材先看原话点的文件名（`harness/plan/named_files.py`）：先认完整的文件名，再认不带后缀的名字；“存成 voice.wav”说的是结果，不算素材。没点名时用能处理的那一个，视频排在一起给的录音前面，两个以上视频就问（`PLAN_MATERIAL_AMBIGUOUS`）。单步操作里点名的文件没有给（`PLAN_MATERIAL_NOT_SUPPLIED`）或没有需要的画面、声音（`PLAN_MATERIAL_UNREADABLE`）时先问，不换成别的文件，LUT、字体和逐字稿也一样；没点名而另有可用的素材时，用的是哪一个写进 `assumptions`（`source`）。局部修订“换成 c.mp4”而没有收到 c.mp4 时同样先问。同一个素材里别的片段已经用过的部分，默认不能再用（`EDIT_MATERIAL_ALREADY_USED`），一次回答里也不能把同一部分放进两个片段；作品自己设了 `allow_source_reuse` 时可以，编号候选里先列没用过的部分。

抽帧和提取音频只在整句的时间都读懂时才直接执行（`harness/intent/time_list.py`）：读不懂的时间（`1:5`、`0:60`、`00:01:02:10`）、剩下的数字（“5、10、15秒”里的 5 和 10、“第90帧”、“截3帧”而只给了一个时间）、与时间并列的别的东西（“5秒和片尾”“0:05时刻和主角出场时”），都算没有读全，任务单不给单步，不会只做读懂的那一部分。并列的一项里没有时间，又不只是在说截图或提取这件事本身，就算没读懂；时间后面跟着什么词（“时刻”“附近”“主角回头的瞬间”）不影响这个判断。只有一个时间却说“各截一张”、点到片尾或结尾这类没给时间的位置，同样算。文件名、列表编号、采样率和张数对得上的“两帧”不算。修剪的入点、出点有读不懂的时间或帧数时同样不直接写入。文件名里的数字不当成时间、音量或倍速：给来的素材按全名认，其余带已知后缀的名字按字母数字串或引号认。

整句只是截图、提取声音或查看文件参数，但时间、采样率、声道没说全或没给文件时（`harness/intent/step_values.py`），任务单只留这个单步，`missing` 里有 `step-values`，`ask` 问缺的那几样，并引用没读懂的时间；不去猜是哪类视频，也不接到工作流上。下一轮只答“5秒、10秒”或“48k，立体声”就补进原来的要求接着做，答话里带的文件格式一起补进去；答话里有别的事则当成新要求。没有素材时同一个问题里一起要文件。句子里还有别的活（“口播去掉停顿，再截图”）时照常路由。

`source-snapshot` 按计划里写定的哈希核对每个来源文件，对不上（`SOURCE_HASH_MISMATCH`）或找不到就停下，不把当时磁盘上的内容记作基线。所以它与读取素材的步骤谁先谁后都一样，不需要排在前面；A3 在最后再核对一次。

任务单的 `delivery_mode` 不是 `PRODUCE` 或 `REVISION` 时，只有抽帧、提取音频、查看参数有计划可编；会改作品或渲染的请求报 `PLAN_NOTHING_TO_RENDER`（只要方案、分析，或原话说先不要渲染），要可编辑工程的报 `PLAN_TEMPLATE_UNAVAILABLE`。两者都不带问题，由调用者改为交出文字方案。用户说“出片”以后，同一个请求再按成片编译。

## 验收

A4 的渲染读回同时核对版本与文档：渲染结果的 `document_sha256` 必须等于读回作品的文档指纹（第 6 批）。

门与报告见 `docs/architecture-v3/05-acceptance.md` 与 `contracts/acceptance-profiles/`。A5 内容检查（`runtime/content_checks.py`）只在验收配置把 A5 设为 `blocking` 时编进计划：`local-revision` 与 `produce` 是，`fast-path` 不是（快路径报告里 A5 为 `not_run`）。A5 门按 `params.checks` 逐项运行，每项给出 `passed`、`failed`、`not_applicable` 或带原因的 `not_run`；列入 `a5_observation_only` 的检查失败时改记为 `observation`，写进报告的观察项、不阻断（检出率不达标时的降级办法）。报告最多写“程序验收通过”，不写看听、内容或审美结论。
