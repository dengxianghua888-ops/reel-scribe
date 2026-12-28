# 本地接入

这是实验性源码的检查入口，未宣称完成任何特定客户端的安装验收。先从仓库根执行：

```bash
python3 scripts/verify_library.py structure
python3 scripts/install_doctor.py --root "$PWD"
```

Python 3.9.6 仅是通用库历史开发记录，不是整库支持声明；影视子项目要求 Python >=3.11。当前自动化目标为 Ubuntu / Python 3.11–3.13，另在 macOS 上跑运行时核心、色彩与打包子集。原生 Windows 可以读取技能库与做依赖诊断，执行操作会以 `PLATFORM_UNSUPPORTED` 拒绝，可改用 WSL（未验证）；分层支持与未验证平台见 [支持矩阵](support-matrix.md)。Skill 文本与注册读取不要求媒体依赖。FFmpeg／ffprobe、字体、Pillow、NumPy、ASR 等按具体操作条件使用，以诊断结果和对应合同为准，不必一次安装所有依赖。

从源码目录直接运行不需要安装本库。要一次装好 Python 侧的可选依赖，可以按组选：

```bash
python3 -m pip install -e ".[color,still]"       # 调色、胶片质感、静帧、字幕覆盖与内容检查
python3 -m pip install -e ".[color,still,dev]"   # 再加测试、格式化与官方 MCP SDK
```

版本与 CI 锁定一致。`retrieval` 组是可选的本机嵌入模型，默认的检索不需要它，CI 也没有安装验证过；FFmpeg 与字体仍要由系统安装。macOS 上 Homebrew 默认的 `ffmpeg`（CI 上是 9.1）不带 `zscale` 滤镜，HDR 与 Log 色彩转换会失败，需要安装 `ffmpeg-full`，并用 `EDITING_FFMPEG`、`EDITING_FFPROBE` 指向它；`install_doctor.py` 的 `ffmpeg-color-filters` 会列出缺哪些滤镜。

## MCP

客户端启动命令为 `python3`，参数为本仓库 `scripts/mcp_server.py` 的绝对路径，传输方式为 stdio。服务通过标准输入输出交换 JSON-RPC；直接运行后等待输入属于正常行为。

请求信封必须包含 `jsonrpc: "2.0"`、字符串 `method`，以及字符串或整数 `id`；布尔、浮点和 `null` 不作为 MCP 请求 ID。通知省略 `id`。有合法 ID 的无效信封返回 `-32600`；不能关联合法 ID 的解析错误、非对象或非法 ID 仅在 stderr 写固定诊断，不回显输入内容，也不向 stdout 写含 `id:null` 的协议包。后续合法请求继续处理。这是本地 MCP 的受限处理策略，不是完整通用 JSON-RPC batch 或客户端互操作验收。

工具：

- `list_skills`：列出本地注册；不执行媒体操作。
- `diagnose_installation`：报告本地依赖，可传入具体 request 检查对应分支。所选操作的结果在 `selected_operation`；`work-version` 下的 `work-delivery`、`host-bridge` 与生成适配的 `generation-task`、`model-text`、`model-text-deepseek` 也接受，后三者不探测远端服务、密钥与网络。
- `run_operation`：直接请求。接收明确的 runtime request，写入新的独占工作目录。

协议版本支持 `2025-11-25`（最新）以及更早的 `2025-06-18` 等版本，按客户端请求协商。每个工具都声明 `outputSchema`，结果同时放在 `structuredContent` 与文本里，两份内容相同。

### 工具组（可选，默认关闭）

默认只有上面三个工具，已有客户端不受影响。设置环境变量 `EDITING_MCP_GROUPS` 后（没有同时设 `EDITING_SKILL_TOOL_EXPOSURE` 时按 `atomic` 档处理），每个操作各有一个带参数说明的工具，另有 `describe_tool` 查完整参数：

| 取值 | 开放的工具 |
| --- | --- |
| 组名，逗号分隔，例如 `inspect,work` | 这些组：`inspect` 取证、`plan` 编译计划与候选、`work` 作品修改与撤销、`render` 预览导出、`audio` 混音、`color` 调色、`caption` 字幕、`generate` 可能付费的生成与文本账本、`admin` 派生与登记 |
| `T1`、`T2`、`T3` | 按模型档位：T3 只给 `inspect`、`plan`、`work`（28 个工具），T2 再加渲染、音频、调色、字幕（54 个），T1 全部 |
| `all` | 全部 63 个 |

工具清单会占用模型的上下文，估算 T3 约 1.7 万 token、T2 约 3.2 万、全部约 3.7 万，所以按需打开。必须同时设置 `EDITING_SKILL_WORK_ROOT`。

- **哈希与版本由服务保管**：只写文件路径，服务会填 SHA-256；`work_version_read` 读到的版本自动带进之后的修改。文件自上次使用后变过，第一次会以 `SOURCE_CHANGED_SINCE_LAST_USE` 拒绝并说明，再次调用才接受新内容；作品被别处改过会以 `WORK_VERSION_CONFLICT` 要求重新读取；没读过作品就修改会以 `WORK_NOT_READ` 拒绝；
- **没人给过的值不替模型兜底**：给出的文件不存在时，一次列出全部缺的文件（`SOURCE_NOT_FOUND`），并提示去问用户；素材没标色彩时，提示先问用户再写 `caller-declared`。执行成功的结果里，`taken_on_trust` 列出程序没有逐项核实、只以调用方说法为准的参数，例如用户口头说的色彩、相机 Log 格式、`author: human`；用户没说过的，要在答复里写明是假设。`run_operation` 的结果同样列出；
- 相对路径从工作根目录算起，不能用它指到根目录之外；每次运行的输出目录由服务新建；
- 四个注解由操作清单里登记的副作用生成。`generate` 组的发送动作可能付费，仍需单独授权；
- 工具与 `run_operation` 走同一个执行器，检查与回执相同；
- 它与下文 `EDITING_SKILL_TOOL_EXPOSURE` 的 `composite`、`drilldown` 两档只能二选一，同时设置时服务以 `TOOL_SURFACES_EXCLUSIVE` 拒绝启动。

### 精简入口（可选，默认关闭）

默认入口是总技能说明与路由表，Agent 要常驻约 1.9 万 token。精简入口只留硬性规则（约 1 千 token），由程序做第一步路由。源码仓库和插件里都能用。

打开方法：新建一个 JSON 文件，内容是 `{"schema": "harness-config/1", "slim_entry": true}`，把它的绝对路径写进环境变量 `EDITING_HARNESS_CONFIG`，再重启客户端。

- **打开后会怎样：** 服务在初始化说明里给出 `registry/entry-slim.md`，并多一个 `route_request` 工具，把用户原话变成下一步：读哪个入口、问哪一个问题、从哪些候选里选，或直接执行哪些操作。返回的路径相对 `library_root`。
- **旧入口：** 技能列表里仍有 `editing-skill-library`，说明的最后一行会让 Agent 不再读它。
- **与工具档位：** `composite`、`drilldown` 两档下，讲工具的一节自动换成那两档的工具。
- **效果：** 在测过的三个模型上都比长入口准：DeepSeek Flash 83.8% 对 72.6%，V4 Pro 88.9% 对 80.8%（[2026-12-23](https://github.com/dengxianghua888-ops/reel-scribe/blob/main/evals/reports/2026-12-23-deepseek/README.md)）；换一批题再测，Flash 87.4% 对 79.3%（[2026-12-25](https://github.com/dengxianghua888-ops/reel-scribe/blob/main/evals/reports/2026-12-25-entry-choice/README.md)）；OpenAI `gpt-6-luna` 77.7% 对 59.9%（[2026-12-25](https://github.com/dengxianghua888-ops/reel-scribe/blob/main/evals/reports/2026-12-25-openai/README.md)）。题目都是合成的说法。用这三个模型时建议打开；其他模型还没有测，所以默认关闭。

三个基础工具通过 `tools/list` 显式声明四个布尔注解，按 [MCP ToolAnnotations 规范](https://modelcontextprotocol.io/specification/2025-11-25/schema#toolannotations) 描述实际处理器：

| 工具 | readOnlyHint | destructiveHint | idempotentHint | openWorldHint |
| --- | --- | --- | --- | --- |
| `list_skills` | true | false | true | false |
| `diagnose_installation` | true | false | true | false |
| `run_operation` | false | true | false | true |

前两个工具读取本地注册、绑定文件及依赖信息；诊断会运行本地工具的版本/媒体探测，不安装、下载或调用联网 Provider。只读工具的 destructiveHint 和 idempotentHint 在协议中不影响语义；重复探测的结果仍可随环境变化。

`run_operation` 的工作根目录只限制本次输出目录，不是所有副作用的沙箱：请求可修改目录外既有 Work、批处理或 Provider 账本，显式联网分支可发送付费请求。因此不能声明为只读、仅新增或封闭交互。已有输出目录会被拒绝，即使上次失败并留下部分文件；换新目录是新执行，不是通用重试或恢复协议。个别分支的事件键、版本检查或 send-once 去重，不构成整个工具的幂等承诺。调用前应核实上次 receipt、既有存储状态及具体分支合同。

这些注解仅是客户端提示，不替代权限、费用授权或验收。服务启动、`tools/list`、`list_skills` 和 `diagnose_installation` 不要求 `DEEPSEEK_API_KEY`；`.mcp.json` 的 `env_vars` 是可传递变量名列表，不是必填凭据声明。只有选定对应 Provider 的发送分支才要求其密钥；本地准备、读取、预算记账等分支不因此要求联网凭据。

执行操作前，在客户端环境中设置 `EDITING_SKILL_WORK_ROOT` 为你选择的绝对目录。每次 `work_dir` 必须是其下尚不存在的新目录。FFmpeg 与 ffprobe 可通过 `EDITING_FFMPEG`、`EDITING_FFPROBE` 指定。不要把密钥写进仓库。

`EDITING_SKILL_TOOL_EXPOSURE` 选择这一进程的工具面（架构 v2 工具组 v1，`runtime/tool_groups.py`）；不设置时用 `contracts/tool-surface.json` 的 `default_exposure`，阶段 1 放行前为 `atomic`：

| 档位 | 列出的工具 |
| --- | --- |
| `atomic` | 上表三个工具，行为与之前相同 |
| `composite` | `list_skills`、`diagnose_installation` 与 15 个分组工具：`work_*`、`edit_*`、`render_preview`、`review_check`、`media_*`、`transcript_words`、`style_search`、`guide_search` |
| `drilldown` | 同上，再加 `describe` 与 `invoke`；未列出的操作（含直接请求 `run_operation`）经这两个工具下钻 |

后两档按作品 ID 与工作区内的相对路径工作，哈希、版本、写入租约与运行目录由运行时持有。工作区按下面的顺序确定：设置了 `EDITING_SKILL_WORKSPACE`（绝对路径）就用它；否则用宿主随每次调用告知的项目文件夹（Codex 支持，2026-12-22 用 CLI 0.179.0 实测，在 Codex 里打开放作品的文件夹即可，不用设变量）；再否则用服务的启动目录。库根目录与磁盘根目录不会被当成工作区，三者都不可用时以 `WORKSPACE_REQUIRED` 拒绝。宿主把当前会话标为只读时，会写文件的分组工具以 `HOST_READ_ONLY` 拒绝，读取照常。运行目录默认在工作区的 `.reel-scribe/runs/` 下，设置了 `EDITING_SKILL_WORK_ROOT` 则用它。分组工具的写入都经写入通道（`runtime/write_channel.py`）：同一进程第一次写某个作品时取得该作品的写入租约，进程退出时释放；租约有效期间，其他写者与不带租约的 `work-version` 写入都会被拒绝。默认档在架构 v2 阶段 1 放行后由 `scripts/activate_v2.py` 改为 `drilldown`，同时换上 v2 入口与两张场景卡，见源码仓库 `docs/architecture-v2/08-execution-plan.md`。

`.codex-plugin/` 和 `.mcp.json` 是待验证的插件接入定义。仓库不附带已安装证明；`contracts/portable-resource-edges.md` 中的个人机器流程属于历史开发说明，不能直接复制本机路径执行。按所用客户端的实际配置方式接入此 stdio 服务。配置中的相对 `args`、`cwd` 与 `env_vars` 字段不能视为跨客户端通用格式；手动接入时使用脚本绝对路径，并按客户端支持的环境变量配置方式设置工作根目录。

## 执行器

阅读具体 Skill 及其输入合同后，才构造 request。CLI 接口：

```bash
python3 runtime/editing_runtime.py run \
  --request /absolute/path/request.json \
  --work-dir /absolute/path/new-exclusive-run
```

这是命令接口示意；仓库不提供虚构的通用 request。输出 receipt 只记录执行范围，不能替代真人视听或编辑器工程验收。

## 音频与可迁移性

本仓库保留 `runtime/rubberband_stream.cpp`，不分发开发机上编译的 helper 或 Rubber Band 二进制。有声变速默认依赖固定身份的 Rubber Band helper，因此该默认路径在本预览中尚不能直接运行。路由说明与当前实现一致：只有显式选择 `audio_backend.kind="ffmpeg-atempo"` 才使用另一后端，其证据范围不同。

当前 wrapper 含 macOS 接口，runtime 还要求 helper 身份绑定，因此不能把“任意编译成功”理解为支持该严格路径。1×、无声和明确选择的其他音频后端各按自己的合同执行；FFmpeg atempo 路径不继承 Rubber Band 路径的严格音频证据。

Provider 代码是可选执行适配。加载、路由、列举 Skill 不要求 DeepSeek，也不要求任意生成模型。若选择联网分支，凭据、费用和请求授权由运行 Agent 处理。

### MCP long operations and cancellation

The stdio reader remains available for `ping` and `notifications/cancelled`
(`params.requestId`) while tools run on one serialized execution lane. Responses
may arrive out of order; match them by JSON-RPC ID. At most 16 tool calls are
pending. Supply `_meta.progressToken` on `tools/call` for start/execution/finish
notifications; these are lifecycle milestones, not a fabricated percentage.
Cancellation is cooperative: queued runtime operations retain a FAILED cancellation
receipt, and owned media subprocess groups are stopped and reaped. A provider
request already in flight is not remotely cancelled or refunded by this signal;
its ledger/result must still be reconciled. Pure Python/provider work without a
cancellation checkpoint can finish normally. Closing stdin waits for pending
work; it is not a cancellation request.

Still-image encoding has a 120-second watchdog covering frame generation, blocked
pipe writes and encoder completion, with a maximum 36,000 frames and 30 billion
output pixels per request. Timeout/cancellation preserves diagnostics and partial
outputs; it does not certify the partial file as a deliverable.
