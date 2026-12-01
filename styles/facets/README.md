# 风格刻面（架构 v2 阶段 1 纵切，R1.10）

这里是阶段 1 风格最小集的实际文件，状态都是 `draft`：不进路由池，不注册为模型可见入口（冻结规则见 `CHANGELOG.md`）。设计与字段说明见 `docs/multi-style/06-pack-assembly.md`，示例见 `docs/multi-style/examples/`。

## 选定的三个包装包

都继承 `speech-packaging-base`（口播包装基础流水线），共用一套剪辑方法与字幕底，只换设计系统与组件：

| 包 | 设计系统 | 组件 |
| --- | --- | --- |
| `speech-spec-redline` 红黑参数看板 | `tech-redblack` | `spec-table`（已有）、`value-callout` |
| `speech-bold-statement` 观点大字 | `bold-type-yellow` | `quote-giant`（已有）、`number-impact` |
| `speech-notebook-companion` 陪伴手记 | `paper-highlighter` | `highlighter-stroke`、`margin-note` |

六个组件对应路线图里的“规格表、引语大字、关键词强调等约 6 个组件”。`speech-editorial-magazine` 不在第一批。

## 目录

- `design-systems/<id>.json`：设计系统刻面。`runtime/design_tokens.py` 按画布解析成颜色、字号、版位像素与运动参数。
- `components/<id>/component.json` 与 `template.html`：组件的属性表与模板。`runtime/component_render.py` 校验属性、绑定字体、填模板，交给 `runtime/html_render.py` 离线渲染。模板只用 CSS 与 WAAPI 动画，属性经转义的 JSON 与 `textContent` 进入页面。
- 字体只从 `styles/fonts/fonts.json` 绑定：渲染时按所用字形取子集写入临时工程，回执记录来源与子集的哈希。现在三个设计系统都用 Noto CJK（OFL）暂代，正式字体选定后改绑定。

## 还没有的

- 带透明通道的输出（荧光划线要叠在人物画面上）：要先让 `visual-layer-render` 接受带透明的图层。
- 其余四个组件、`style-pack-compile`、`style-route` v0、B1-P 与 B1-A 复跑脚本。
