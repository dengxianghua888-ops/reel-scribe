# 01 现状诊断与外部调研：路由与编排为什么要重做

本章先说清楚现在的路由与编排怎样工作、缺口在哪里，再整理外部做法里能借鉴什么、不该照搬什么，最后推出 v3 的十条设计原则。数字均取自 2026 年 12 月 14 日 `claude/cool-pascal-gsshm8` 分支的实际文件；外部结论附原始链接，见文末。

## 一、这次要解决的六个问题

| 编号 | 问题 | 判断标准 |
| --- | --- | --- |
| O1 | 把用户原话、意图、已有作品与素材合成一份上下文，识别核心场景与核心意图，命中正确的能力 | 任务单逐字段的准确率，而不只是“选中了哪个 Skill” |
| O2 | 保证效果，并在少数场景做出别人做不到的上限 | 端到端完成率、pass^k、程序硬门通过率；旗舰场景有独占的确定性质量 |
| O3 | 强模型不被兜底拖慢，弱模型（千问、DeepSeek、开源小模型）有保底完成率与准确率 | 同一任务集在不同模型上的完成率差距；强模型触发兜底的比例 |
| O4 | 庞大体系下怎样调度、排布 | 并行度、单写者、失败恢复、重复计算 |
| O5 | 标准化验收 | 每次交付都有程序生成的验收报告，模型不能自己填“通过” |
| O6 | 运行效率 | 开工前常驻 token、模型调用数、墙钟时间、缓存命中率 |

## 二、现状：一条请求现在怎样被处理

| 环节 | 现在的做法 | 证据 |
| --- | --- | --- |
| 入口 | 入口 Skill 要求先读注册表、路由协议和能力交接合同 | `skills/editing-skill-library/SKILL.md`（1,218 字节） |
| 路由 | 由模型通读一份中文规则书自行判断；注册表的 `routing` 字段直接写着 `agent-semantic; see router.md` | `registry/router.md` 26,767 字节、177 行、20 个二级标题；`registry/skills.json` 35,998 字节、69 条 |
| 常驻成本 | 开始工作前约 60 KB 文本进入上下文 | v2 估算约 2.2 万 token |
| 素材 | 路由只看文字；素材探测、信号测量要等进入工作流后才调用 | `media-inspect`、`media-signal-scan`、`sync-offset-measure` 已存在，但不参与路由 |
| 输出 | 没有结构化的路由结果；否定与冻结约束只是规则书里的一句“先写进任务单” | v2 的 `task-spec/1` 尚未定稿 |
| 编排 | 工作流 SKILL.md 用文字列出要调用的原子，模型逐步串行调用 | 17 条工作流共引用原子 187 次，`raven-speech-edit` 一条就依赖 16 个原子 |
| 调用面 | 约 56 种操作走同一个 `run_operation`，请求 schema 只有 `{"type":"object"}` | `scripts/mcp_server.py`；工程评审 3.3 |
| 验收 | 各 Skill 文字规则 + `media-qc` + 回执；状态字段多为自我声明 | 43 条 `local-synthetic-tested`，14 条 `experimental-content-unvalidated` |
| 测量 | 路由协议引用的评测集 `evals/query-cases.jsonl` 不存在；回执没有耗时字段 | 工程评审 4.3 |

## 三、八个结构性缺口

**1. 路由把所有推理压在模型身上。** 规则书写得很细，但只有模型读懂并记住全部 20 节才能用。强模型大多能做到；弱模型面对长上下文和很多选项时会掉点。外部的大规模测量显示，同一个检索加选择流程，候选工具从 15 个增加到 640 个时准确率从 92.4% 降到 78.2%；在 8B 级模型上，46 个工具全部失败，缩到 19 个就能完成。我们现在给模型的是 69 个入口加一本规则书。

**2. 路由不看素材。** “帮我剪一下”配三条等长、音频互相关很高的机位文件，与配一条游戏录屏加解说，应走完全不同的路线。现在的路由只读文字，素材信号要到工作流内部才出现，于是要么多问一句，要么猜。

**3. 路由结果没有结构，也没法测量。** 没有任务单，冻结约束、交付形式、子意图只存在于模型的“理解”里，后续步骤无法程序核对；没有评测集，路由准确率从未测过。

**4. 只有一条执行路径。** 不论接的是哪家模型，看到的工具、规则、输出约束都一样。DeepSeek 的严格模式要求所有字段必填且禁止额外字段，Qwen3 的推理模型不宜使用以停止词驱动的 ReAct 模板，本地开源模型需要语法约束解码才能稳定输出 JSON。这些差异今天都落在模型自己身上。

**5. 机械步骤也由模型串行驱动。** 探测、转写、信号测量、抽帧本可并行，现在由模型一轮一轮地调用；每次重试都重算；工具身份哈希单次估算约 1.7 秒，没有缓存。

**6. 判断与机械没有分开暴露。** 工作流里“选哪一条重复 take”是判断，“按词边界吸附剪点”是机械，但两者都写在同一份说明里交给模型。弱模型在机械部分出错的概率远高于判断部分。

**7. 验收结论分散，且可被叙述覆盖。** 能交付报告的规则写在合同里，但没有一份由程序从回执生成的验收报告。模型在最终回复里写“已完成”，没有机制核对它与读回结果是否一致。

**8. 效率不可见。** 回执没有耗时，没有每任务 token 与调用数汇总，无法知道时间和钱花在哪一步。

## 四、可以直接依靠的长处

这些是 v3 的地基，也是“兜底”能够成立的前提：

| 长处 | 为什么对 v3 重要 |
| --- | --- |
| fail-closed 合同、源哈希绑定、回执 `operation-receipt/1` | 每一步都能被程序判定成功或失败，**验证器可以充当质量估计器**；级联与弱模型兜底的关键就是便宜可靠的验证 |
| Work 存储的版本令牌（乐观并发）与三方撤销 | 单写者调度、失败重放、局部修订可以安全进行 |
| 8 个 `*-plan-compile` 编译器与 `style-recipe-compile` | 模型只给语义选择，编译器补齐机械细节；这正是弱模型需要的分工 |
| 能力交接合同的四种读回判定（已应用、未应用、部分应用、未知） | 验收与降级有现成口径 |
| 确定性的 stdlib 运行时与 FFmpeg 工具链 | 调度器、缓存、门禁都能在 CI 里离线测试 |
| 中文口播逐词剪辑链路、色彩 10 个原子、影视解说完整流水线 | 旗舰场景的差异化来源 |

## 五、外部做法：哪些能借，怎么借

| 方向 | 代表做法 | 关键证据 | 我们怎么借 |
| --- | --- | --- | --- |
| 工具检索 | RAG-MCP、MCP-Zero、Dynamic ReAct、Red Hat Tool RAG | RAG-MCP 把工具选择准确率从 13.62% 提到 43.13%，提示 token 减半以上 | 能力卡检索召回，模型只看 3–8 个候选 |
| 渐进披露 | Anthropic Agent Skills（元数据 → 正文 → 文件）、Tool Search Tool（`defer_loading`，常驻 3–5 个核心工具） | 官方建议 SKILL.md 正文 500 行以内 | 入口只常驻硬规则与能力索引摘要；强模型档直接用宿主的工具搜索 |
| 少即是多 | “Less is More”小模型工具调用 | 同一 8B 模型 46 个工具失败、19 个成功 | 工具暴露数量做成档位旋钮 |
| 约束解码 | XGrammar、vLLM 结构化输出、DeepSeek 严格模式、OpenAI `strict` 与 `allowed_tools` | 格式错误可以在解码层消除 | 为每家 Provider 生成兼容的 schema 方言；弱档强制约束解码 |
| 模型路由与级联 | RouteLLM、FrugalGPT、AutoMix | FrugalGPT 报告最高 98% 成本下降；综述指出质量估计器是关键 | 用我们的程序门做质量估计器，只在验证失败时升级 |
| 计划—执行分离 | LLMCompiler、LAVE | LLMCompiler 最高 3.7 倍提速、6.7 倍省钱、准确率约 +9%，对开源模型同样有效 | 计划图 + 确定性调度器，只读节点并行 |
| 工作流复用 | Agent Workflow Memory、Agentic Plan Caching、AFlow | AWM 相对提升 24.6% 与 51.1%；APC 成本降 50.31%、延迟降 27.28%，保持约 96.6% 的效果；AFlow 让小模型在特定任务上以 4.55% 的成本追平 GPT-4o | 强模型跑通并过门的计划抽象成模板，弱模型只填槽 |
| 提示优化 | GEPA（DSPy） | 反思式提示进化，用少量试跑在 Qwen3-8B 等小模型上有效 | 以自动指标为目标，为每个模型家族离线优化消歧与填槽提示 |
| 接口设计 | SWE-agent 的 ACI | 带校验的编辑命令、简洁输出、明确成功信息显著提升成功率 | 拒绝时返回冲突项与可放宽项；成功时返回读回摘要 |
| 可靠性度量 | τ-bench 的 pass^k | 零售域 pass^1 约 61%，pass^8 跌到约 25% | 旗舰任务报 pass^3；保护项违约必须为 0 |
| 投票 | 自洽投票 | 智能体任务上多数投票有显著收益，大部分收益在 4 个样本内；单样本正确率低于 0.5 时投票反而有害 | 只在答案可归一化的选择题上投票，且先测单样本正确率 |
| 语义路由器 | vLLM Semantic Router（ModernBERT 分类） | 用小分类器做意图分流，延迟与成本低 | 数据积累后再考虑蒸馏小分类器，不作为起步方案 |
| 多代理 | Anthropic 多代理研究系统、2026 年多代理适用性文章 | token 用量解释了约 80% 的效果差异；更好的单代理提示常能追平多代理 | 默认单主 Agent；只读取证在长素材上才并行 |
| 视频剪辑 Agent | EditDuet（Editor + Critic）、CutClaw（编剧—剪辑—评审，音频锚点对齐）、提示驱动的剪辑 Agent、Descript Underlord | Underlord 文档明确说明结果非确定、可选模型 | 评审放在独立上下文，但只出观察；音频锚点与转写是剪辑的主坐标 |
| 视频记忆 | HAVEN 等分层视频记忆（全局—场景—片段—实体） | 分层索引加检索支撑长视频问答 | 素材画像分两层：路由用的轻量简报，取证用的分层索引（阶段 2） |
| 自动评审 | VLM 作为剪辑评审 | 与人工一致率中到高，但样本小 | 只做预筛；用“缺陷注入”自动校准，不依赖人工标注 |

## 六、不照搬的做法

| 做法 | 不照搬的理由 |
| --- | --- |
| 每个场景配一个专职子代理 | 剪辑的关键判断顺序相关，拆开后各自为战；token 成本线性上升；v2 V6 已定判断留在主上下文 |
| 用模型评审决定“通过” | 校准数据不足时会把偶然的通过当成能力；违反“不因构建成功预填通过” |
| 一开始就训练自有路由模型 | 没有评测集和日志之前，训练没有目标函数；先用规则 + 检索 + 提示，积累数据后再判断是否值得蒸馏 |
| 对自由文本做多数投票 | 答案无法归一化时投票没有意义 |
| 按公开榜单给模型分档 | BFCL 等榜单在多轮工具调用上的数字各家差异大，Epoch AI 也指出其存在缺陷；我们的任务需要自己的探针 |
| 用更长的规则书修补弱模型 | 规则越长，弱模型越容易漏读；应把规则搬进代码 |

## 七、十条设计原则

| 编号 | 原则 | 落在哪里 |
| --- | --- | --- |
| P1 | **能确定的先由程序确定。** 交付形式、否定与冻结、显式参数、时间表达、素材事实，用规则和测量得出，不交给模型猜 | [02](02-intent-routing.md) 第三节 R0–R2 |
| P2 | **素材也是意图。** 路由同时看原话、作品状态与素材简报 | [02](02-intent-routing.md) 第二节 |
| P3 | **生成题变选择题。** 程序先列出候选（重复 take、剪点、参数取值），模型只选编号 | [03](03-model-tiers.md) K5、[04](04-orchestration.md) 第三节 |
| P4 | **护栏是旋钮，不是另一套产品。** 同一条管线，按模型档位打开不同的护栏；强模型默认关掉大部分 | [03](03-model-tiers.md) 第三节 |
| P5 | **档位由探针决定，品牌只是冷启动的先验。** | [03](03-model-tiers.md) 第二节 |
| P6 | **验证器就是质量估计器。** 只在程序门失败或置信不足时重试、升级或降级 | [03](03-model-tiers.md) 第五节、[05](05-acceptance.md) |
| P7 | **模型决定，程序执行。** 计划是一张带类型的图，由确定性调度器执行；写入只有一支笔 | [04](04-orchestration.md) |
| P8 | **降级不造假。** 做不到的部分降为可编辑计划或分析，并在报告里写明；不变量对所有档位一样硬 | [03](03-model-tiers.md) 第六节 |
| P9 | **结论由程序出。** 验收报告从回执生成，模型叙述不得超过报告 | [05](05-acceptance.md) 第四节 |
| P10 | **每一层都能单独测量。** 前端、检索、消歧、计划、执行、验收各有离线指标，不需要真人参与 | [05](05-acceptance.md) 第五、六节 |

## 参考

- RAG-MCP：[arXiv 2505.03275](https://arxiv.org/abs/2505.03275)；MCP-Zero：[arXiv 2506.01056](https://arxiv.org/abs/2506.01056)；Dynamic ReAct：[arXiv 2509.20386](https://arxiv.org/abs/2509.20386)；大规模工具选择测量：[arXiv 2607.15593](https://arxiv.org/abs/2607.15593)；语义工具发现：[arXiv 2603.20313](https://arxiv.org/abs/2603.20313)；[Red Hat: Tool RAG](https://next.redhat.com/2025/11/26/tool-rag-the-next-breakthrough-in-scalable-ai-agents/)
- Anthropic：[Advanced tool use](https://www.anthropic.com/engineering/advanced-tool-use)、[Tool search tool](https://platform.claude.com/docs/en/agents-and-tools/tool-use/tool-search-tool)、[Equipping agents with Agent Skills](https://www.anthropic.com/engineering/equipping-agents-for-the-real-world-with-agent-skills)、[Skill authoring best practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices)、[Building effective agents](https://www.anthropic.com/engineering/building-effective-agents)、[Multi-agent research system](https://www.anthropic.com/engineering/multi-agent-research-system)、[When to use multi-agent systems](https://claude.com/resources/articles/building-multi-agent-systems-when-and-how-to-use-them)
- 小模型工具调用：[Less is More, arXiv 2411.15399](https://arxiv.org/abs/2411.15399)；[Dynamic Tool Dependency Retrieval, arXiv 2512.17052](https://arxiv.org/abs/2512.17052)；[xLAM](https://huggingface.co/Salesforce/Llama-xLAM-2-8b-fc-r)、[APIGen, arXiv 2409.03215](https://arxiv.org/abs/2409.03215)
- 约束解码与 Provider：[XGrammar, arXiv 2411.15100](https://arxiv.org/abs/2411.15100)、[vLLM structured decoding](https://vllm.ai/blog/struct-decode-intro)、[DeepSeek function calling](https://api-docs.deepseek.com/guides/function_calling)、[Qwen function calling](https://qwen.readthedocs.io/en/latest/framework/function_call.html)、[OpenAI function calling](https://developers.openai.com/api/docs/guides/function-calling)
- 模型路由与级联：[RouteLLM, arXiv 2406.18665](https://arxiv.org/abs/2406.18665)、[FrugalGPT, arXiv 2305.05176](https://arxiv.org/abs/2305.05176)、[Routing and cascades review](https://web.stanford.edu/~shuhuiq/blog/review-routing-cascades.html)、[vLLM Semantic Router, arXiv 2510.08731](https://arxiv.org/abs/2510.08731)
- 计划与工作流：[LLMCompiler, arXiv 2312.04511](https://arxiv.org/abs/2312.04511)、[AFlow, arXiv 2410.10762](https://arxiv.org/abs/2410.10762)、[Agent Workflow Memory, arXiv 2409.07429](https://arxiv.org/abs/2409.07429)、[Agentic Plan Caching, arXiv 2506.14852](https://arxiv.org/abs/2506.14852)、[GEPA, arXiv 2507.19457](https://arxiv.org/abs/2507.19457)、[SWE-agent, arXiv 2405.15793](https://arxiv.org/abs/2405.15793)
- 可靠性与投票：[τ-bench, arXiv 2406.12045](https://arxiv.org/abs/2406.12045)、[Aviary, arXiv 2412.21154](https://arxiv.org/abs/2412.21154)、[SLM-MUX, arXiv 2510.05077](https://arxiv.org/abs/2510.05077)、[BFCL](https://gorilla.cs.berkeley.edu/leaderboard.html)、[Epoch AI 对 BFCL 的评审](https://epoch.ai/benchmarks/berkeley-function-calling-leaderboard/review)
- 视频 Agent 与评审：[EditDuet, arXiv 2509.10761](https://arxiv.org/abs/2509.10761)、[Prompt-driven agentic video editing, arXiv 2509.16811](https://arxiv.org/abs/2509.16811)、[LAVE, arXiv 2402.10294](https://arxiv.org/abs/2402.10294)、[CutClaw, arXiv 2603.29664](https://arxiv.org/abs/2603.29664)、[Descript Underlord](https://www.descript.com/underlord)、[HAVEN, arXiv 2601.13719](https://arxiv.org/abs/2601.13719)、VLM 剪辑评审：[arXiv 2609.04253](https://arxiv.org/abs/2609.04253)、[arXiv 2608.16745](https://arxiv.org/abs/2608.16745)
