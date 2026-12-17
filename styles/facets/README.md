# 风格刻面（架构 v2 阶段 1 纵切，R1.10）

这里是阶段 1 风格最小集的实际文件，状态都是 `draft`：不进路由池，不注册为模型可见入口（冻结规则见 `CHANGELOG.md`）。设计与字段说明见 `docs/multi-style/06-pack-assembly.md`，示例见 `docs/multi-style/examples/`。

## 选定的三个包装包

都继承 `speech-packaging-base`（口播包装基础流水线），共用一套剪辑方法与字幕底，只换设计系统与组件：

| 包 | 设计系统 | 组件 |
| --- | --- | --- |
| `speech-spec-redline` 红黑参数看板 | `tech-redblack` | `spec-table` 规格表、`value-callout` 数值标注 |
| `speech-bold-statement` 观点大字 | `bold-type-yellow` | `quote-giant` 引语大字、`number-impact` 数字冲击 |
| `speech-notebook-companion` 陪伴手记 | `paper-highlighter` | `highlighter-stroke` 荧光划线、`margin-note` 页边批注 |

六个组件对应路线图里的“规格表、引语大字、关键词强调等约 6 个组件”。`speech-editorial-magazine` 不在第一批。

## 目录

- `design-systems/<id>.json`：设计系统刻面。`runtime/design_tokens.py` 按画布解析成颜色、字号、版位像素与运动参数。
- `components/<id>/component.json` 与 `template.html`：组件的属性表与模板。`runtime/component_render.py` 校验属性、绑定字体、填模板，交给 `runtime/html_render.py` 离线渲染。模板只用 CSS 与 WAAPI 动画，属性经转义的 JSON 与 `textContent` 进入页面。
- 字体只从 `styles/fonts/fonts.json` 绑定：渲染时按所用字形取子集写入临时工程，回执记录来源与子集的哈希。现在三个设计系统都用 Noto CJK（OFL）暂代，正式字体选定后改绑定。

## 组件

| 组件 | 运动 | 版位 | 要点 |
| --- | --- | --- | --- |
| `spec-table` | slide | 人物旁、全屏 | 只点亮正在讲的那一行 |
| `value-callout` | wipe | 人物旁、下三分之一 | 一次只标一个数；数值与单位同行；可带升降箭头（CSS 画，不依赖字形） |
| `quote-giant` | punch | 全屏 | 原话大字，强调段下划线 |
| `number-impact` | punch | 全屏、上部横带 | 整屏一个数字；字号按字数确定性计算，不靠测量，所以与字体加载时机无关 |
| `highlighter-stroke` | stroke-draw | 下三分之一、上部横带 | 便签上一句话，荧光笔从左向右只划一处，笔速每字 0.07 秒（0.3–0.9 秒） |
| `margin-note` | fade | 页边（只在 16:9 有） | 页边一条手记，竖线先画出；竖屏没有页边版位，会以 `SLOT_NOT_ALLOWED` 拒绝 |

每个组件声明自己的运动类型，设计系统不允许时以 `MOTION_NOT_ALLOWED` 拒绝。六个组件各有 640×360 第 2 秒的黄金帧（`tests/runtime/fixtures/golden/`）。

## 叠在画面上

`component_render.render(..., alpha=True)` 输出透明底的 ProRes 4444 MOV，交给 `visual-layer-render` 作为图层，按“透明度 × 不透明度”叠在人物画面上（见 `contracts/visual-layer-contract.md`）。

## 风格包与编译

`styles/packs/` 下是基础包 `speech-packaging-base` 与三个包装包，按 `docs/multi-style/schemas/style-pack.schema.json` 校验。`runtime/style_pack_compile.py`（v0）把一个包、素材画像（`material-profile/1`）、剪辑映射（保留的源区间及其成片起点，可由 `edit_map_from_document` 从作品读出）与画布编译为 `style-plan/1`：

1. 解析刻面并记录摘要：包文件、设计系统、组件（属性表加模板）；
2. 信号映射到成片时间：整段被剪掉的作废（`SIGNAL_CUT`），跨剪点的单独标出（`SIGNAL_CROSSES_CUT`）；
3. 规则匹配：`where` 只支持 `length_chars` 比较与 `part_of(类型)`，其他写法在编译前拒绝；
4. 调度：按优先级从高到低，同屏最多一个组件，`min_gap_ms` 按同一规则两次出现的起点计；退出方式为 `on-topic-change` 时，下一次触发处交接；
5. 版位：`<版位>-opposite` 取人脸对侧；人脸框不可用时避让人脸的规则只用全屏版位，声明了字幕带时不与之相交；
6. 放不下的事件写明原因，按规则降级为字幕强调（`FALLBACK`）或放弃（`DROPPED`），整屏组件的区间记为字幕让位区间。

计划不自动应用；`render_jobs` 给出每个已排事件的组件渲染参数，`stale` 指出编译后哪些输入变了。

## 应用与局部修改

经写入通道：`apply_style_plan {style_plan: 文件}` 把计划渲染成透明图层（`style.<实例>`）写入作品，`set_component_props {instance_id, props}` 只重渲染一个实例；`add_component` 不经风格包直接加一个组件（检查与包相同，实例名 `adhoc-<组件>-<n>`），`remove_component` 去掉一个实例。可用的组件与设计系统由下钻工具 `style_components` 列出。应用风格计划会替换全部 `style.` 图层，包括直接加的。都走提议、提交、读回；实例信息在 `notes.style_plan`。冻结整组 `notes` 会挡住这两个操作，需要时冻结具体的 `notes.<键>`。

## 风格路由

`runtime/style_route.py`（v0）给一份素材画像在这些包里选方向，输出 `style-route-result/1`。只是建议，不编译也不应用。`local_capabilities` 列出本库对这份画像现在能做的能力。

## 还没有的

- 节奏、字幕、影调、声音刻面（编译时记入 `degrades`）。
- 字幕、影调、声音刻面；字幕刻面建成前，计划里的强调词与让位区间不会作用到作品字幕（E6 脚本在评测成片里处理整屏让位，见 `evals/e6/README.md`）。
