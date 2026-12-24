# 01 详细评审：架构与工程质量

基线：`32595ca`（main 与本分支相同）。范围：`runtime/`、`scripts/`、`tools/editor-adapters/`、影视解说子集
`workflows/raven-film-recap/douyin-film-recap/`、`tests/`、CI、注册表、合同与文档之间的一致性。
本评审只看代码、接口与工程流程，不评价剪辑效果，不构成真实素材、编辑器或用户链验收。

与已有材料的分工：[2026-11-17 全仓代码审查](../20261117-repository-review.md)修的是具体缺陷；
[架构 v2](../architecture-v2/README.md)讨论的是模型可见面、路由与评测方法。本文关注二者之间那一层：
**代码怎么组织、加一个能力要改几处、出错时能不能看清、测试和 CI 能不能托住后续改造**。
与 v2 重叠的结论只引用，不重复论证。

## 一、本次实际执行了什么

| 检查 | 环境 | 结果 |
|---|---|---|
| `verify_library.py structure` | Python 3.13 | PASSED：69 条注册（原子目录 52、场景 17）、580 张风格卡、2,248 条本地链接 |
| 顶层测试（CI 同一组目录） | Linux / Python 3.13.18 / FFmpeg 6.1.1，CI 固定版本的 numpy、Pillow、pydantic、PyYAML、opencolorio | 1,624 通过、14 跳过、1 失败（缺 CJK 字体，装字体后复跑通过）；耗时约 10 分钟；见第六节 |
| 影视子集 `validate_skill.py` + pytest | 同上，按 `constraints/linux-py312-review.txt` 安装 | 927 项；25 项因可选依赖跳过；首次 46 项失败，均为缺 `fonts-noto-cjk`，装字体后复跑全部通过 |
| 影视子集覆盖率（只算 `src/`） | pytest-cov | 9,512 条语句，约 84% |
| ruff：CI 规则集 | ruff 0.16.9 | 通过 |
| ruff：扩大规则集（只读统计） | 同上 | 见第五节 |
| MCP stdio 握手 | `scripts/mcp_server.py` | 客户端请求 `2025-11-25` 时回落到 `2025-06-18`；三个工具 |
| 运行时探针 | 合成 lavfi 素材 | 错误分类、回执体积、工具身份哈希次数，见下文 |
| 最近 main CI | GitHub Actions run `46264165755` | 全绿；关键路径 `runtime-and-packages` 约 10 分钟，影视作业约 2.5 分钟 |

规模：通用运行时 58 个模块、15,763 行；影视子集 `src/` 15,762 行；顶层测试 15,802 行、1,637 项；
Markdown 947 个文件、约 5.1 万行。

## 二、总体判断

**正确性与可追溯性是这个仓库最强的部分，结构与可演进性是最弱的部分。**

“失败即关闭”的合同、对输入字节的哈希绑定、不可覆盖的运行目录、兜底 FAILED 回执、进程组取消、
工具身份锁、付费调用的 UNKNOWN 不重放与预算预留，这些在开源剪辑工具里少见，而且有成体系的回归测试托底。
问题在于：这些保证是靠一个越来越大的中心文件、若干份手工同步的清单和高度压缩的代码风格撑起来的。
继续按现在的方式加能力，每加一个操作要同步改 6 处以上，漂移已经出现（见 3.2）；而架构 v2 计划的
工具组、修改编号、读回分级，都需要先有机器可读的操作清单与请求 Schema 才能落地。

| 维度 | 评价 | 一句话 |
|---|---|---|
| 正确性 / 失败即关闭 | 优 | 合同校验严格，错误码稳定，异常兜底完整 |
| 数据完整性 / 可追溯 | 优 | 来源、产物、运行时源码与工具身份都进回执 |
| 安全 | 良 | 无 shell 拼接，SQL 参数化，Provider 禁止重定向、限响应体；未写威胁模型 |
| 测试 | 良，有缺口 | 数量多、错误路径覆盖好；9 个操作在仓库内没有测试；基础设施重复，平台单一，宿主测试在 CI 中跳过 |
| 错误可诊断性 | 良 | 错误码清楚；不是结构化对象，部分实现缺陷被归为合同错误 |
| 模块化 / 依赖结构 | 中偏弱 | 中心文件兼任内核、媒体封装、渲染、调度与 CLI；157 处函数内延迟导入规避循环 |
| 扩展成本 | 弱 | 操作的注册信息分散在 6 处以上，已有漂移 |
| 接口机器可读性 | 弱 | 56 种请求只有 Markdown 合同与手写校验，没有 Schema |
| 可观测性 | 弱 | 回执没有时间戳与耗时；无日志 |
| 性能 | 中 | 工具二进制在每次调用前后整文件哈希；CI 关键路径 10 分钟 |
| 代码一致性 | 中偏弱 | 新旧模块两种风格；1,015 处单行多语句 |
| 打包与发行 | 中 | 顶层无 `pyproject`；1,193 行手工成员清单；演示视频约 24 MB 在 Git 中 |
| 文档 | 中 | 合同详实；状态页停在 09-27，`docs/` 根目录平铺 49 个文件 |

## 三、架构层发现

### 3.1 中心文件兼任五种角色，靠延迟导入维持

`runtime/editing_runtime.py`（1,489 行）同时是：

1. **内核工具库**：`require`、`exact_keys`、`source`、`write_json`、`fingerprint`、`sha256`、`span`、`number`……
   其他模块共 164 处从它导入，其中 157 处写在函数体内（`require` 144 次、`exact_keys` 86 次、`source` 55 次）；
2. **进程与工具封装**：`owned_process`、`exec_tool`、`Tools`（含视频/音频时钟观察）；
3. **渲染实现**：`normalize_plan`、`render`、Rubber Band 音频准备、字幕 ASS 生成；
4. **调度器**：`execute()` 是 190 行的 `if op == ...` 链，圈复杂度 51，覆盖 56 种操作；
5. **CLI 与回执封装**：`run()`、`main()`。

调度器导入所有操作模块，操作模块又从调度器导入内核函数，形成双向依赖，只能用函数内导入打破循环。
后果：

- 模块的依赖关系在文件头看不到，静态分析与 IDE 跳转失效，改一个内核函数的签名要全文搜索；
- git 历史里改动最频繁的三个文件正是 `editing_runtime.py`（10 月以来 20 次）、`work_ops.py`（18 次）、
  `dependency_discovery.py`（18 次），几乎每个新能力都要碰它们；
- 运行时不是 Python 包，所有入口（MCP、脚本、78 处测试）都靠 `sys.path.insert` 拼接模块搜索路径，
  58 个模块共享一个扁平命名空间（`color_ops`、`local_undo` 这类名字有与第三方包撞名的风险）。

一个约束需要在改造时保留：回执的 `runtime_source_snapshot` 和 `runtime_files` 用
`Path(__file__).parent.glob('*.py')` 采集源码哈希，**只看 `runtime/` 一层**。若把代码移进子包而不改成
递归采集，回执对运行时源码的绑定会悄悄变弱。

### 3.2 操作的注册信息分散在 6 处以上，已经漂移

新增一个运行时操作，需要手工同步：

| 位置 | 内容 |
|---|---|
| `runtime/editing_runtime.py::execute` | 派发分支 |
| `runtime/dependency_discovery.py` | `ATOMIC_REQUIREMENTS` 依赖表、`BRANCH_KEYS` 与 `_selected_requirements` 分支逻辑 |
| `registry/skills.json` | 条目、`runtime_operations`、`atomic_dependencies` |
| `contracts/*.md` | 请求字段与结果说明 |
| `atomic/<id>/SKILL.md` | 模型读的说明 |
| `contracts/package-members.json` | 打包成员 |

`verify_library.py structure` 只核对注册表与 `SKILL.md` 目录，不核对派发表与依赖表。本次核对发现：
**`host-bridge`、`work-delivery`、`generation-task`、`model-text`、`model-text-deepseek` 五个操作可以经
`run_operation` 执行，但把同样的请求交给 `diagnose_installation` 会直接抛
`REQUEST_LOCAL_ATOMIC_OPERATION_UNKNOWN`**（已在本地复现）。这是一个小缺陷，但它说明手工清单已经开始漂移。

### 3.3 请求合同不可被机器读取

56 种操作的请求格式只存在于 Markdown 合同和各模块里的 `exact_keys(...)` / `require(...)` 调用中。
MCP 的 `run_operation.request` 在 `inputSchema` 里只是 `{"type": "object"}`，整个工具描述 467 字节。

- 模型只能先读 `SKILL.md` 与合同，再手写严格 JSON；调错了只能靠运行后的错误码回推；
- 无法在执行前校验、无法自动生成参考文档、无法做“合同与实现一致”的测试；
- 架构 v2 的约 10 组命名空间工具（[03 §四](../architecture-v2/03-taxonomy.md)）每个都需要带类型的输入，
  没有 Schema 就只能再写一遍手工描述，形成第 7 处清单。

对照：影视子集用 pydantic 模型并导出 13 份 JSON Schema，这一侧已经是机器可读的。

### 3.4 六套 SQLite 存储，各自实现连接、版本与迁移

| 存储 | 模块 | 版本 |
|---|---|---|
| Work 作品库 | `work_ops.py`、`delivery_ops.py` | `user_version=1` |
| 批量队列 | `batch_ops.py` | 1 |
| DeepSeek 文本账本 | `deepseek_text.py` | 2 |
| 通用文本账本 | `model_text_generic.py` | 1 |
| 生成任务账本 | `generation_tasks.py` | 4 |
| 影视发送守卫 | 影视子集 `send_guard.py` | 独立 |

- `deepseek_text.py` 与 `model_text_generic.py` 结构几乎相同：`_NoRedirect`、规范化 JSON、`prepare` /
  `send_once` / `settle_cost`、预算表，各一份 schema。后者已经是“OpenAI 兼容 + Provider 配置”的通用形态，
  前者是更早的专用实现；
- `work-delivery` 首次写入时在 **v1** 作品库上 `CREATE TABLE IF NOT EXISTS delivery_events`，不升 `user_version`。
  同一个版本号因此对应两种表结构，之后任何迁移都要先探测这张表是否存在；
- 每个存储各写一遍 `connect`、`PRAGMA user_version` 检查、`BEGIN IMMEDIATE` 与超时策略（有的 `timeout=0`，
  有的 `timeout=5`），一致性靠人记。

“UNKNOWN 不重放”“预算先预留”这些不变量本身很好，问题是同一不变量有三到四份实现，修一处容易漏另一处
（11-17 审查的第 4 项就是这类遗漏）。

### 3.5 两套并行技术栈

| 能力 | 通用运行时 | 影视子集 |
|---|---|---|
| ASR | `asr_ops.py` | `asr.py` |
| 字幕排版 | `caption_layout.py`、`caption_style.py` | `subtitle_layout.py`、`subtitles.py` |
| 渲染 | `timeline-render` / `work-render` | `render.py`、`render_timeline.py` |
| QC | `media-qc` 等 | `qc.py`（1,254 行） |
| 依赖诊断 | `dependency_discovery.py` | `doctor.py` |
| 付费调用防重 | 文本 / 生成账本 | `send_guard.py` |

两边技术选型不同（标准库核心 vs pydantic/typer），许可也不同（影视子集 MIT，通用库未设统一许可）。
在许可问题解决之前，**不宜把通用库代码搬进 MIT 子集**；能做的是协议层对齐：回执字段、错误码风格、
“发送前记 UNKNOWN”的语义，以及影视成片接入 Work 版本链的交接格式。

### 3.6 MCP 服务

`scripts/mcp_server.py` 手写 JSON-RPC，结构清楚：单执行线程保证存储写入顺序，输入线程保持对 `ping` 与取消
的响应，输出加锁，不回显可能含密钥的报文。可改进处：

- 支持的协议最高 `2025-06-18`；
- 结果只有 `content[].text`，没有 `structuredContent` / `outputSchema`，客户端要自己解析 JSON 字符串；
- 每次调用 `sys.path.insert` 后导入运行时，模块被缓存后 `EDITING_SKILL_LIBRARY_ROOT` 变化不会生效（目前没有
  这种用法，但行为未写明）；
- 错误路径返回 `str(exc)`，没有结构化错误。

## 四、实现层发现

### 4.1 六处绕过统一进程封装

`exec_tool` / `owned_process` 提供进程组、取消（0.1 秒粒度轮询）、超时、`tool-termination-N.json` 诊断和
来源绑定观察。以下位置直接调用 `subprocess`：

| 位置 | 用途 |
|---|---|
| `color_ops.py:53` | LUT 套用读回解码 |
| `color_check_ops.py:122` | 一致性检查解码 |
| `color_input_ops.py:89` | 输入转换读回 |
| `multicam_ops.py:80` | 同步波形解码（11-17 审查已提出，未处理） |
| `still_ops.py:62` | 静帧编码管道 |
| `texture_ops.py:130` | 胶片质感渲染管道（有自己的看门狗） |

前三处用 `subprocess.run(..., check=True, timeout=600)`：FFmpeg 返回非零时抛 `CalledProcessError`、超时抛
`TimeoutExpired`，二者都不是 `run()` 认作合同错误的类型，会被记成 `INTERNAL_ERROR`（并写 traceback），
而不是 `TOOL_FAILED` 加 stderr 诊断；MCP 取消在这些调用期间最长要等到 600 秒超时。

### 4.2 错误模型

- 错误是 `"CODE: detail"` 字符串，调用方只能按前缀解析；没有字段路径、没有可选值提示（例如
  `UNSUPPORTED_OPERATION` 不给出最接近的操作名）、没有“可否重试”标记；
- `run()` 把 `KeyError` / `TypeError` 与 `ContractError` 并列处理：调用方传错结构和实现自身的键访问缺陷都落到
  同一分支，后者既没有 `internal_error` 标记也没有 traceback。

### 4.3 可观测性

- `operation-receipt/1` 没有开始时间、结束时间与耗时，也不记录每次工具调用的耗时。
  `docs/local-benchmark.md` 已经因此把历史回执的时间记为 `NOT_RECORDED`；架构 v2 阶段 0 的 E0 遥测也需要这些字段；
- 一份失败回执约 15.5 KB，大部分是运行时源码哈希，而且 `runtime_source_snapshot` 与 `runtime_files` 是同一批文件
  的两份记录；
- 运行时与 MCP 都没有日志输出（stderr 只有协议错误提示）。

### 4.4 工具身份校验的重复开销

`Tools.binary()` 在每次 `ffmpeg` / `ffprobe` 调用的前后各对可执行链做一次整文件 SHA-256。实测：
`media-inspect` 12 次、`frame-extract`（3 帧）24 次、`audio-extract` 20 次。本环境的 FFmpeg 是动态链接的
小文件，开销可忽略；按 80 MB 静态构建估算（本机 SHA-256 约 0.07 秒/80 MB），`frame-extract` 一次约多花
1.7 秒，长链 `work-render` 会更多。这是估算，未在静态构建上实测。

### 4.5 代码风格与复杂度

- 新模块（色彩层、`work_color.py`）接近 PEP 8；较早的模块（`work_ops.py`、`batch_ops.py` 等）是压缩风格：
  `ruff` 统计 687 处分号连写、328 处冒号后同行语句，单行最长 888 字符。11-17 审查已建议单独发纯格式化 PR，尚未执行；
- 圈复杂度超过 25 的函数 13 个，最高的是 `drama_domain.validate_content`（109）、`validate_variant`（93）、
  `editing_runtime.execute`（51）、`resource_edges.closure`（37）、`batch_ops.batch_render`（33）；
- `zip()` 未加 `strict=` 的 58 处（B905）。在“失败即关闭”的代码里，长度不等时静默截断是潜在风险点，
  需要逐处确认是否应当等长。

### 4.6 平台假设

`owned_process` 依赖 `os.killpg`、`start_new_session`，批量锁依赖 `fcntl`，都是 POSIX 专有。Windows 上
不会在启动时报“不支持”，而是在取消或批量操作时才失败。`docs/support-matrix.md` 已说明未验证 Windows，
但代码没有前置守卫。运行时本身没有声明最低 Python 版本（文档提到历史 3.9.6，CI 只测 3.12，README 徽章写 3.11+）。

## 五、工程流程

### 5.1 测试

做得好的：

- 测试数量大（顶层 1,637 项、影视 927 项），错误路径和“拒绝而不是降级”的断言很多；
- 合成 lavfi 素材让媒体测试确定、可重放；回归测试按审查编号命名，可追溯；
- 影视子集 `src/` 覆盖率约 84%。

问题：

- **9 个操作在公开仓库里没有任何测试**：`sync-offset-measure`、`multicam-plan-compile`、`media-signal-scan`、
  `event-plan-compile`、`caption-coverage-check`、`cue-alignment-check`、`localization-plan-compile`，以及挂在
  `work-version` 下的 `host-bridge`、`work-delivery`。对应的 7 个模块（`multicam_ops`、`highlight_ops`、`caption_ops`、
  `cue_ops`、`localization_ops`、`host_bridge`、`delivery_ops`，共 891 条语句）覆盖率为 0。前 7 个在注册表中的状态是
  `local-synthetic-tested`。按 [证据范围说明](../evidence-scope.md)，历史测试证据没有随仓库分发；但对公开快照的读者来说，
  这个标签与“仓库里能跑的测试”不一致，正是 AGENTS 所说的“不因注册预填通过”要避免的情形；
- Python 3.13 下有 710 条 `ResourceWarning`：测试里 41 处 `with work_ops.connect(...) as db:`，`sqlite3` 连接的
  `with` 只提交或回滚、不关闭连接。运行时代码自身都显式关闭，没有这个问题；
- 顶层没有 `conftest.py`，78 处 `sys.path.insert`；`ref()` 这类辅助函数在 10 个测试文件中各写一遍；
- 测试依赖固定的 Linux 字体路径（`/usr/share/fonts/opentype/noto/...`）。缺字体时 46 项逐个失败，
  在 macOS 本地开发时同样如此。作者有意“不静默跳过”，这个原则没问题，但应当在收集阶段给出一条明确失败，
  并允许用环境变量或 `fc-match` 定位字体；
- CI 没有安装 Blender，`*_host.py` 宿主测试在 CI 中不执行；
- `docs/multi-style/validate_examples.py` 和 `docs/multi-style/tools/` 不在 CI 中（本地运行通过，需要 `jsonschema`）；
- 没有性质测试（帧率解析、区间合并、字幕断行、色彩数值单调性都适合）；
- 没有用 pytest 标记区分慢测试、媒体测试和宿主测试，无法按需快速跑一小组。

### 5.2 CI

- 只有 Ubuntu + Python 3.12；影视包声明 `>=3.11`，主要用户平台是 macOS（`tts-macos`、Apple Log、Blender），
  都没有自动化覆盖；
- 关键路径约 10 分钟，没有并行（pytest-xdist）与 apt 缓存；
- ruff 只开致命错误和未使用名称，格式化与 B 类规则未纳入；
- 没有依赖更新机制（Dependabot / Renovate），Actions 用版本标签而非提交哈希；
- 顶层缺 `CONTRIBUTING.md`、`SECURITY.md`、PR 模板与 pre-commit 配置（影视子集有自己的 `CONTRIBUTING.md`）。

### 5.3 打包与依赖

- 顶层没有 `pyproject.toml`。运行时可选依赖（numpy、Pillow、opencolorio）的固定版本只写在 CI YAML 里；
  `runtime/requirements-analysis.txt` 仍写着“numpy 只在 `sync-offset-measure` 需要”，而依赖表里另有 9 个色彩与画面操作需要 numpy；
- `contracts/package-members.json` 手工列出 1,193 个成员。显式成员的初衷（不让开发缓存混进包）是对的，
  但每加一个文件都要改清单，适合改为“包含规则 + 排除规则 + 显式例外”，由脚本生成并在 CI 中比对；
- `docs/assets/readme/` 约 25 MB，其中两段演示 MP4 与两张 WebP 动图约 24 MB，占 Git 包体约 90%，
  每次克隆都要下载。

### 5.4 文档

- `docs/` 根目录 49 个文件，其中 33 个是带日期的运行记录、审查与设计稿，平铺在一起；
- `docs/development-status.md` 停在 2026-09-27（架构 v2 阶段 0 已列出更正）；
- `registry/router.md` 引用的 `evals/query-cases.jsonl` 不在仓库中；
- 四个独立版本号（库 `v0.3.0-alpha.1`、运行时 `0.17.0-dev`、MCP/插件 `0.1.0`、影视包 `0.3.0`）已在
  `docs/packaging.md` 说明含义，没有问题，但没有 Git 标签与之对应；
- 通用库没有许可证。`LICENSES.md` 写明“公开源码不自动授予使用、修改、再分发或商业使用的完整授权”。
  这是所有者的决定，不是工程问题，但它直接影响外部采用与贡献，列入需要你决定的事项。

## 六、顶层测试结果

| 项 | 结果 |
|---|---|
| 用例 | 1,637 项：1,624 通过、14 跳过、1 失败 |
| 失败 | `test_reference_composition.py::test_actual_libass_layout_evidence_survives_temporary_workspace`，原因同影视子集：缺 `NotoSansCJK-Regular.ttc`。安装 `fonts-noto-cjk` 后该文件 28 项全部通过 |
| 耗时 | 608 秒（含覆盖率统计）；与 CI 关键路径约 10 分钟一致 |
| 最慢用例 | 打包构建与可复现性（每项 11–13 秒）、作品调色 A/B 预览与渲染门禁（每项约 10 秒） |
| 覆盖率 | `runtime/` 约 79%（11,294 条语句）；`tools/` 约 77%；`scripts/` 显示为 0%，因为测试以子进程方式调用这些脚本，覆盖率工具没有跟踪子进程，**不代表没有测试** |
| 覆盖率为 0 的运行时模块 | `multicam_ops`、`host_bridge`、`delivery_ops`、`localization_ops`、`highlight_ops`、`cue_ops`、`caption_ops`（见 5.1） |
| 警告 | 710 条 `ResourceWarning`（测试中未关闭的 SQLite 连接）、1 条 `DeprecationWarning` |

## 七、保留清单：改造时不能丢的东西

后续任何重构都应保留以下性质，并用现有回归测试证明没有丢：

1. 运行目录必须是新目录，失败也写完整回执与产物清单；
2. 来源与控制文件“同一缓冲哈希并解析”（`verified_json`）；
3. 工具身份在一次运行内锁定，变化即失败；
4. 进程组级取消，部分产物保留；
5. 付费调用先记 UNKNOWN 再发送，UNKNOWN 不重放，预算先预留后结算；
6. 作品写入以 `expected_version` 做乐观并发，局部撤销与保护项门禁；
7. 回执绑定运行时源码哈希，并在运行结束时复核未被替换；
8. 静态定义、技术验证、真实作品效果与最终交付四种状态分开表述。
