# 首页演示素材来源

`docs/assets/readme/` 中的演示图片与视频（`banner.jpg`、`overview.jpg`、`workflow.jpg`、`speech.jpg`、`revision.jpg`、`versions.jpg`、`packs.jpg`、`architecture.jpg`、`grade.jpg`、`texture.jpg`、`log.jpg`、`look.jpg`、`captions.jpg`、`showcase.webp`、`showcase.mp4`）使用以下素材制作；`docs/assets/readme/en/` 中是同样内容的英文标注版本。

## 画面

- **来源**：Netflix Open Content 短片《Sparks》，© Netflix, Inc.，按 [Creative Commons Attribution 4.0 International](https://creativecommons.org/licenses/by/4.0/) 许可提供。
  - 动态画面取自 `https://s3.amazonaws.com/download.opencontent.netflix.com/sparks/sdr/Sparks_SDR_UHD_4096x2160_5994fps.mov`。
  - Log 对比画面取自同一来源 `sparks/aces_image_sequence_59_94_fps/` 下的 ACES 帧。
- **改动**：
  - 截取 100、108、148、156、180、76 秒起各约 3.5 秒，缩放为 1920×1012、29.97 fps 并重新编码。
  - 用本库的原子操作套用调色层、胶片质感（光晕、颗粒、暗角）与中文字幕。
  - Log 对比画面由 ACES 帧经 OpenColorIO 编码为 S-Log3，再用 `color-log-transform` 转回 Rec.709。
  - `revision.jpg` 的画面取自同一部作品的两个版本：用 `timeline-revise` 只缩短第二个镜头、更换最后一句字幕，再分别用 `work-render` 渲染；字幕文字为演示所写，不是原片台词。
  - `versions.jpg` 的画面由 `video-reframe` 从同一镜头裁出 9:16、4:5 和 1:1 三种画幅。
  - `packs.jpg` 的六个组件由 `runtime/component_render.py` 渲染成透明图层，叠在 76 秒处同一帧画面上；图中的数字与文字为演示所写，不是原片内容。
  - 加入说明文字、对比分屏和片尾标题。
- 这些改动不代表 Netflix 或原作者认可本项目。

## 文字

图中说明文字用 Noto Sans CJK SC 渲染（SIL Open Font License 1.1）；字体文件不随仓库分发。

## 示意图

- `workflow.jpg` 中的对话与步骤是使用示例，不是某一次运行的完整日志。
- `overview.jpg` 与 `architecture.jpg` 是能力结构示意，不含演示素材；其中的数字由 `tests/packaging/test_status_facts.py` 与仓库内容核对。
- `speech.jpg` 中的文稿和停顿时长是为说明做法而写的示例，不是真实录音的剪辑结果。
