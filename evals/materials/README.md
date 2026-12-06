# 评测素材：公开来源

E6 的首段素材（R0.11）、E7 的片段与 `zh-cut-truth` 都只用公开语料（[12 章](../../docs/multi-style/12-open-evaluation.md) R1）。规则：

- 许可只接受 CC0、公有领域、CC BY 与 CC BY-SA；带 NC（非商业）或 ND（禁止演绎）条件的、没写许可的，一律不用。逐个文件核对，不按分类推断。
- 媒体不进仓库：仓库只放候选登记、获取脚本与锁文件（URL、许可、作者、SHA-256、截取区间）；媒体下载到本地缓存。
- 用到的每个文件都写署名与改动说明，沿用本库的材料级通知做法。

| 文件 | 做什么 |
| --- | --- |
| [registry.json](registry.json) | 候选：要遍历的 Commons 分类与已知文件，各自用于哪个实验、截哪一段 |
| [fetch.py](fetch.py) | `discover` 列出分类里的视频，`check` 按 Commons 元数据判许可，`fetch` 下载允许的文件并写锁文件 |

Wikimedia 的接口要求 User-Agent 带运维者联系方式（`COMMONS_USER_AGENT`），脚本每秒最多一次请求，遇到 429 就停下并提示稍后再跑，不自动重试。

```sh
export COMMONS_USER_AGENT="EvalMaterialFetcher/0.1 (你的邮箱)"
python3 evals/materials/fetch.py discover "Category:COSCUP 2022" --use E6-R0.11 E7 --registry evals/materials/registry.json
python3 evals/materials/fetch.py check --registry evals/materials/registry.json
python3 evals/materials/fetch.py fetch --registry evals/materials/registry.json --cache ~/eval-media --lock evals/materials/materials.lock.json
```

现状（2026-12-06）：云端会话里放行 Commons 后，接口对这台机器的出口返回 429（请求过多），未取到候选；需要在运维者自己的机器上、用带联系方式的 User-Agent 运行上面三步。测试 `tests/evaluation_cases/test_materials_fetch.py` 用替身检查许可规则、礼节与锁文件内容。
