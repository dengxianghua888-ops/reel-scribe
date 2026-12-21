# 02 迭代方案：先补护栏，再拆内核，最后打通模型面

本方案只安排工程工作。**不包含任何真人测试**：没有真人盲评、剪辑师或观众评审、真人修改链、
看片听检、用户访谈或评审池。每一项的验收都是可以在 CI 或本地脚本里自动判定的条件。
你在真实作品上测试后给出的反馈，作为后续迭代的输入单独处理。

规模用“小 / 中 / 大”表示相对工作量，不写日历工期；顺序与依赖见每一轮的说明。

## 原则

1. **行为不变优先。** 拆分、格式化、清单化都先证明“同一请求得到同一回执结果”，再做行为改动。
   每个行为改动单独成 PR，附回归测试。
2. **只加字段，不改字段。** 回执、存储、MCP 输出的变更都以追加为主；需要改结构时走显式迁移，旧数据保持可读。
3. **不破坏冻结。** 架构 v2 已决定在阶段 1 放行前不新增路由入口与模型可见注册项。本方案不新增原子、风格卡或场景，
   工具组（3.3）属于 v2 阶段 1 的既定交付。
4. **保留清单不可丢。** [01 第七节](01-review.md#七保留清单改造时不能丢的东西)列出的 8 条性质，每轮结束都要由测试证明仍然成立。

## 总览

| 轮次 | 主题 | 主要产出 | 依赖 |
|---|---|---|---|
| 第一轮 | 止血与护栏 | 修复已发现的漂移与错误分类；补齐无测试操作；回执计时；CI 补齐 | 无 |
| 第二轮 | 内核拆分与单一操作清单 | 内核模块、操作清单、56 份请求 Schema、结构化错误、纯格式化 | 第一轮的一致性测试 |
| 第三轮 | 存储、模型面与打包 | 存储基础层与迁移、账本收敛、MCP 升级与工具组、顶层打包 | 第二轮的清单与 Schema |
| 第四轮 | 自动化评测基础设施 | 遥测汇总、批跑 harness、数值黄金基线、宿主与跨平台 CI | 第一轮计时字段；第三轮工具组 |

---

## 第一轮：止血与护栏

目标：把本次评审发现的具体缺陷修掉，并装上能阻止同类问题再发生的自动检查。全部是小改动或纯追加。

| 编号 | 任务 | 规模 | 做法要点 | 自动化验收 |
|---|---|---|---|---|
| 1.1 | 操作一致性测试，修复诊断漏项 | 小 | 为 `host-bridge`、`work-delivery`、`generation-task`、`model-text`、`model-text-deepseek` 补依赖行；新增测试：派发表操作集合 = 依赖表键集合 = 注册表 `runtime_operations` 并集 | 新测试在修复前的提交上失败、修复后通过；`diagnose_installation` 对 56 种操作都不再抛 `REQUEST_LOCAL_ATOMIC_OPERATION_UNKNOWN` |
| 1.2 | 统一进程执行 | 中 | 在 `exec_tool` 旁增加返回字节流的变体（同样走进程组、取消轮询、超时、诊断文件）；6 处直接 `subprocess` 改用它。`multicam_ops` 只换执行通道，**`-ss` 位置不动**，避免改变测量语义 | 用假 FFmpeg（返回非零 / 挂起 / 输出不足）逐处断言：失败为 `TOOL_FAILED` 且有 `tool-termination-N.json`；设置取消后 1 秒内返回 `cancelled: true`；不再出现 `INTERNAL_ERROR: CalledProcessError` |
| 1.3 | 回执计时与工具调用轨迹 | 小 | `operation-receipt/1` 追加 `started_at`、`finished_at`、`elapsed_seconds`、`tool_calls[]`（可执行文件名、参数摘要哈希、耗时、退出码、终止原因）；运行时版本升到 `0.18.0-dev`；`report_benchmark.py` 读取新字段，旧回执仍按 `NOT_RECORDED` 处理 | 回执字段测试；新旧回执混合的报告测试；`operation-contract.md` 同步 |
| 1.4 | 测试环境与卫生 | 小 | 字体通过 `EDITING_TEST_CJK_FONT` 或 `fc-match` 定位，缺失时在收集阶段给出一条明确失败（CI 设置为必须存在），不再散成 47 个失败；测试里 41 处 `with connect(...)` 改用 `contextlib.closing`；之后在 pytest 配置中把 `ResourceWarning` 设为错误 | 无字体环境下只有一条带安装指引的失败；Python 3.13 下 `ResourceWarning` 为 0 |
| 1.5 | CI 补齐 | 中 | 多风格 `validate_examples.py` 进 CI；ruff 增加 `B905`（逐处确认后加 `strict=True` 或注释说明）；Python 3.11 / 3.13 矩阵；apt 与 pip 缓存；`--durations=25` 输出；Dependabot（pip 与 Actions） | 所有新作业通过；B905 为 0 或每处有 `noqa` 与理由 |
| 1.6 | 文档事实纠偏 | 小 | `development-status.md` 只更新工程事实（注册 69 条、原子目录 52、场景 17、CI 范围），优先级表述沿用 v2 阶段 0；`requirements-analysis.txt` 改为指向 3.6 的 extras 或删除；`router.md` 对 `evals/` 的引用标明“未随仓库分发” | `verify_library.py structure` 通过；新增断言：状态页中的计数与注册表一致 |
| 1.7 | 补齐无测试操作，纠正注册状态 | 中 | 为 9 个无测试操作写合成素材测试：`sync-offset-measure`（三种方法，含已知偏移的合成音轨）、`multicam-plan-compile`、`media-signal-scan`、`event-plan-compile`、`caption-coverage-check`、`cue-alignment-check`、`localization-plan-compile`、`host-bridge`、`work-delivery`；每个至少覆盖一条成功路径和主要拒绝路径。在测试补齐之前，注册表中对应 7 条的状态改为能如实反映公开仓库现状的值（例如 `historically-tested-evidence-not-distributed`），补齐后再恢复 | 7 个模块覆盖率从 0 提升到不低于 70%；新增一致性测试：状态为 `local-synthetic-tested` 的原子，其运行时操作在 `tests/` 中至少被引用一次 |

第一轮完成的标志：CI 全绿，并且 1.1、1.2 的新测试在修复前的提交上能复现失败。

---

## 第二轮：内核拆分与单一操作清单

目标：让“加一个操作”从改 6 处以上降到改 4 处，并且漏改会被测试拦下；让请求格式第一次变成机器可读。

### 2.1 抽取运行时内核（中）

把 `editing_runtime.py` 中的通用部分搬到几个**不导入任何操作模块**的扁平模块中，保留扁平布局，降低迁移风险：

| 新模块 | 内容 |
|---|---|
| `contract_core.py` | `ContractError`、`OperationCancelled`、`require`、`exact_keys`、`number`、`span`、`fingerprint`、`sha256`、`write_json`、`source`、`verified_json`、`frame_rate` |
| `process_core.py` | 上下文变量、`owned_process`、`exec_tool` 及 1.2 的字节流变体 |
| `media_tools.py` | `Tools`、视频 / 音频时钟观察、`windowed_mix_clock` |
| `timeline_render.py` | `normalize_plan`、`render`、Rubber Band 音频准备 |
| `caption_core.py` | `caption_ass`、`map_captions`、`caption_burn` |

`exec_tool` 目前在函数内导入 `source_binding.ACTIVE_BINDING`，而 `source_binding` 又依赖 `work_color` 等模块；拆分时把这个上下文变量定义移到 `process_core.py`，`source_binding` 反过来从内核导入它，内核因此不依赖任何业务模块。

`editing_runtime.py` 保留 `run()`、`main()` 与派发，并**重新导出**上述名字，外部导入路径不变。
之后按模块逐步把函数内的 `from editing_runtime import ...` 改为文件头导入内核模块。

验收：

- AST 导入图测试：内核模块不导入任何操作模块；操作模块对内核函数没有函数内导入；
- 回执中的 `runtime_files` / `runtime_source_snapshot` 覆盖新文件（若引入子目录，改为递归采集，并有测试）；
- 全部现有测试不改断言通过。

### 2.2 声明式操作清单（中）

新增 `runtime/operations.py`（纯数据加少量函数），每种操作一行：

```text
name, module, function, requirements, branch_key, effects, request_schema, contract, registry_entry
```

`effects` 取值为 `read-only`、`writes-run-dir`、`writes-store`、`paid-provider`，用于 MCP 工具注解与权限提示。

- `execute()` 改为查表后延迟导入，`if` 链删除；
- `dependency_discovery` 的 `ATOMIC_REQUIREMENTS` 从清单派生；与请求内容有关的分支判断仍留在代码里，但分支键来自清单；
- `verify_library.py structure` 增加检查：清单 ↔ 注册表 `runtime_operations` ↔ `atomic/*/SKILL.md` ↔ 合同链接 ↔ 成员清单。

验收：一致性测试覆盖上述五处；`execute` 圈复杂度降到 5 以下；新增一个“假操作”的演练测试证明漏改任一处都会失败。

### 2.3 56 份请求 JSON Schema（大）

在 `contracts/schemas/requests/<operation>.schema.json` 为每种操作写 Draft 2020-12 Schema。

- 初稿由脚本从各模块的 `exact_keys(..., allowed, required)` 调用点提取字段集合，再补类型、枚举与数值范围；
  `work-version`、`work-batch-render` 等按 `action` 分支用 `oneOf`；
- **运行时不依赖 `jsonschema`**，标准库核心保持不变；Schema 只用于 MCP 输入描述、文档生成和测试；
- 差分测试：用现有测试中出现的全部请求样例，加上基于 Schema 自动生成的增删字段、错类型变体，
  断言“Schema 判定”与“运行时合同校验判定”一致（运行时可能有 Schema 表达不了的跨字段约束，这类差异要在 Schema 的
  `description` 中列明并加白名单）。

验收：56/56 有 Schema；差分测试通过；Schema 进入成员清单并被 2.2 的一致性检查覆盖。
建议先做 v2 阶段 1 纵切会用到的操作（`media-inspect`、`transcript-import`、`speech-plan-compile`、`work-version`、
`timeline-revise`、`work-render`、`revision-impact-inspect`、`caption-map`、`caption-burn`），再铺开。

### 2.4 结构化错误（小）

`ContractError` 增加可选的 `code`、`path`（字段路径）、`hint`、`retryable`；回执的 `error` 字符串保持不变，
另加 `error_detail` 对象。`UNSUPPORTED_OPERATION` 给出编辑距离最近的 3 个操作名。`KeyError` / `TypeError`
只在合同校验函数内部转换为合同错误，其余情况按内部错误处理并保留 traceback。

验收：错误码快照测试（现有错误字符串逐字不变）；新增字段测试。

### 2.5 纯格式化（中，分批）

按目录分批执行 `ruff format`：每批一个 PR，只含格式变化，附脚本证明格式化前后每个文件的 AST 相同；
提交哈希写入 `.git-blame-ignore-revs`；已格式化的目录在 CI 中加 `ruff format --check`。
先做测试与脚本，再做运行时，最后做影视子集（其 `pyproject` 已设 `line-length = 100`）。

验收：AST 等价脚本全部通过；CI 格式检查通过。时机需要你决定（见 README 决策 D6）。

状态（2026-12-21）：按决策 D6 在当前分支上执行完毕。没有分成多个 PR，而是每批一个只含格式变化的提交，七个提交都记入 `.git-blame-ignore-revs`；CI 对全仓库运行 `ruff format --check`。配置与偏差见[路线图](../architecture-v3/10-roadmap.md#决策-d6纯格式化工程-25)。

### 2.6 复杂度热点拆分（中）

在 2.3 之后进行：`drama_domain.validate_content`（109）与 `validate_variant`（93）改为表驱动校验；
`batch_ops.batch_render`、`work_ops.work_version` 按 `action` 拆成独立处理函数；`resource_edges.closure` 拆出遍历与判定。
CI 设置 C901 门槛为 25，只对已拆分的文件生效，之后逐步扩大。

验收：行为测试不改断言通过；目标函数复杂度不超过 25。

---

## 第三轮：存储、模型面与打包

### 3.1 存储基础层与显式迁移（中）

新增 `store_core.py`：统一连接参数、`PRAGMA` 检查、`BEGIN IMMEDIATE` 包装、锁超时策略，以及按 `user_version`
注册的迁移函数表。Work 作品库新增 v1 → v2 迁移，把 `delivery_events` 纳入版本；**v1 库保持只读可用**，
写入前需要显式迁移动作，不在读取时偷偷改库。

验收：迁移测试覆盖“v1 无 delivery_events”“v1 已有 delivery_events”“v2”三种库；并发写入冲突测试沿用现有用例。

### 3.2 文本模型账本收敛（中）

把 DeepSeek 专用路径改为通用文本账本的内置 Provider 配置。`model-text-deepseek` 保留为兼容操作：
新调用写入通用账本，旧账本只读可查。“UNKNOWN 不重放”“预算先预留”的不变量用同一组测试覆盖新旧两种库。

验收：旧库各状态（PREPARED / UNKNOWN / SUCCEEDED / 已结算）迁移后的读取与拒绝行为测试；不发生任何网络请求的测试替身。

### 3.3 MCP 升级与工具组 v1（大）

- 协议协商支持 `2025-11-25`；工具结果同时返回 `structuredContent` 与文本；为三个现有工具补 `outputSchema`；
- 按架构 v2 [03 §四](../architecture-v2/03-taxonomy.md) 的设计实现第一批工具组，后端全部来自 2.2 清单与 2.3 Schema，
  工具注解来自 `effects`；版本号、哈希由运行时持有，模型不需要手工搬运；
- `run_operation` 保留，标为“直接请求”。

验收：用官方 MCP Python SDK 作为客户端的集成测试（初始化、列工具、逐个工具的成功与失败调用、取消、进度通知）；
工具组输入 Schema 与 2.3 的请求 Schema 一致性测试。

### 3.4 工具身份校验降本（小）

运行开始与结束时做整文件哈希；中间每次调用先比较可执行链每一环的
`(device, inode, size, mtime_ns, ctime_ns)`，有变化才重新哈希。合同中写明威胁模型的变化：
不防御同权限进程在不改变上述元数据的前提下替换文件（与[打包文档](../packaging.md)对输出目录恶意并发替换的声明同一口径）。

验收：一次 `frame-extract` 的整文件哈希次数从 24 降到常数；`TOOL_IDENTITY_CHANGED` 相关测试全部通过；
新增“运行中替换可执行文件”测试。

### 3.5 回执瘦身（小）

`runtime_source_snapshot` 与 `runtime_files` 合并为一份文件表，另加整体树摘要；运行结束时的复核逻辑不变。
旧字段保留一个版本周期，之后在 CHANGELOG 中公告移除。

验收：回执体积测试；源码被替换时仍报 `RUNTIME_MODULE_SOURCE_CHANGED`。

### 3.6 顶层打包（中）

- 顶层增加 `pyproject.toml`：声明运行时最低 Python 版本与可选依赖组（`color`：numpy、opencolorio；
  `still`：Pillow；`dev`：pytest 等），固定版本与 CI 一致；**不改变“从源码目录直接运行”的用法**；
- `package-members.json` 改为由“包含规则 + 排除规则 + 显式例外”生成，CI 比对生成结果与提交版本；
- README 演示视频与动图改为 GitHub Release 资产引用，之后不再向 Git 树加入大于 1 MB 的媒体（不重写历史）。

验收：在新虚拟环境中 `pip install -e .[color,still,dev]` 后测试通过；成员清单生成结果与当前清单一致；
新增“大文件”CI 检查。

### 3.7 平台守卫与 macOS 作业（小）

运行时入口在非 POSIX 平台上直接返回 `PLATFORM_UNSUPPORTED`；CI 增加 macOS 作业，用 Homebrew FFmpeg 跑运行时核心、
色彩与打包测试子集（按 1.5 的 pytest 标记选取）。

验收：macOS 作业通过；Windows 上的导入测试得到明确错误码。

---

## 第四轮：自动化评测基础设施

目标：为架构 v2 阶段 0 的测量工作准备好不需要人参与的那一半。凡是需要人判断好坏的实验（盲评、评审器与人的一致率、
剪辑师标注）都不在本方案内。

| 编号 | 任务 | 规模 | 做法要点 | 自动化验收 |
|---|---|---|---|---|
| 4.1 | 遥测汇总（对应 v2 E0） | 小 | 基于 1.3 的字段，从一组回执汇总每个任务的调用次数、耗时、工具耗时、失败分类与读回结果；输出 JSON 与 Markdown | 固定回执样本上的报告快照测试 |
| 4.2 | 评测批跑 harness（对应 v2 H4） | 中 | 冻结初态（素材与作品库快照哈希）、独立工作目录、N 次重复、pass^k、成本记录；先用**脚本化代理**（确定性请求序列）跑通 `raven-local-revision` 链路，再接模型代理（需要你提供 API key 与预算上限） | 脚本化代理 10 个修订任务 × 3 次全部可重放，报告包含 pass^3 与调用数 |
| 4.3 | 数值黄金基线 | 中 | 对色彩、字幕排版、渲染时钟记录统计量（如 ΔE2000 中位数、断行结果、帧数与时长），而不是逐像素比对；在固定 FFmpeg 版本下比对，另跑 FFmpeg 6.1 / 7.1 两个版本的矩阵 | 基线文件入库；超出容差即失败；两版本矩阵均通过 |
| 4.4 | Blender 宿主测试进 CI | 中 | 下载固定版本官方 Blender，无界面运行 `*_host.py` 测试 | 该作业中宿主测试不再跳过 |
| 4.5 | 路由离线批跑 | 中 | 用例 JSONL 由维护者与 Agent 编写，期望结果依据注册表与路由规则给出；批跑脚本计算 Hit@1 与“应弃权”正确率，Oracle / Auto / None 三档在路由层比较。不安排人工双人标注与一致率统计 | 批跑脚本与报告格式的测试；用例文件通过 Schema 校验 |
| 4.6 | 性质测试 | 小 | hypothesis 覆盖帧率解析、区间合并、字幕断行、色彩数值单调性与可逆性 | 新测试纳入 CI，固定随机种子 |

---

## 与架构 v2 的衔接

| 架构 v2 事项 | 本方案中的工程前置 |
|---|---|
| 阶段 0：遥测汇总 E0 | 1.3 回执计时 → 4.1 |
| 阶段 0：评测批跑骨架 H4 | 4.2 |
| 阶段 0：路由评测与 E1 | 4.5（只做自动部分） |
| 阶段 0：状态页更正 | 1.6 |
| 阶段 1：工具组 v1 | 2.2 清单 + 2.3 Schema → 3.3 |
| 阶段 1：数据契约 v1（`edit-intent/1`、`write-receipt/1` 等） | 2.3 的 Schema 写法与差分测试可直接复用 |
| 阶段 1：写入通道与修改编号 | 3.1 存储迁移框架 |
| v2 中需要人参与的门槛（G2 盲评、E6 / E7 / E8 中的人工评审、评审池） | 不在本方案内 |

## 不在本方案范围内

- 任何真人测试：盲评、剪辑师或观众评审、真人修改链、看片听检、用户访谈、评审池组织；
- 新增原子、风格卡、风格包、组件或场景（v2 冻结）；
- 剪辑效果与风格质量的改进；
- 通用库许可证的选择（需要你决定）；
- 把通用库代码并入影视 MIT 子集（在许可问题解决前不做）。

## 风险与对策

| 风险 | 对策 |
|---|---|
| 内核拆分引入隐性行为变化 | 2.1 只搬代码与重新导出，不改函数体；全量测试不改断言；回执结果字段逐字比对 |
| 大规模格式化让进行中的分支难以合并 | 按目录分批，先小后大；用 `.git-blame-ignore-revs`；时机由你定 |
| Schema 与运行时校验出现分歧 | 差分测试持续运行；表达不了的跨字段约束显式列白名单 |
| 存储迁移损坏用户作品库 | v1 只读可用；迁移前自动备份到新文件并校验哈希；迁移必须是显式动作 |
| 工具组上线后旧用法失效 | `run_operation` 保留；`list_skills` 标注可见性；CHANGELOG 公告 |
| CI 变长 | pytest 标记分层、xdist 并行、缓存；慢作业只在 main 与 PR 合并前运行 |
