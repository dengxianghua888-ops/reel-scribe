# HTML 组件渲染器（可选依赖）

组件（`styles/facets/components/`）由锁定版本的 HyperFrames 离线渲染。需要时安装：

```sh
cd tools/html-render && npm ci --ignore-scripts      # HyperFrames 0.9.58，按 package-lock.json 的完整性哈希
pip install fonttools==4.60.1                         # 字体子集
```

还需要 Node ≥ 22.19、FFmpeg，以及无界面 Chromium（`EDITING_HTML_BROWSER` 指定路径，或使用 Playwright 安装的 `chromium_headless_shell`）。可行性与风险见 `docs/architecture-v2/reports/hyperframes-spike.md`。不随可移植包分发。
