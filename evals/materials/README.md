# 评测素材：公开来源

E6 的首段素材（R0.11）、E7 的片段与 `zh-cut-truth` 都只用公开语料（[12 章](../../docs/multi-style/12-open-evaluation.md) R1）。规则：

- 许可只接受 CC0、公有领域、CC BY 与 CC BY-SA；带 NC（非商业）或 ND（禁止演绎）条件的、没写许可的，一律不用。逐个文件核对，不按分类推断。
- 媒体不进仓库：仓库只放候选登记、获取脚本与锁文件（URL、许可、作者、SHA-256、截取区间）；媒体下载到本地缓存。
- 用到的每个文件都写署名与改动说明，沿用本库的材料级通知做法。

| 文件 | 做什么 |
| --- | --- |
| [fetch.py](fetch.py) | `discover` 列出分类（含子分类，`--depth` 控制层数）里的视频，`check` 按 Commons 元数据判许可（每次请求查 50 个），`openings` 只下载文件开头一段并切出首段（E6 R0.11 用），`fetch` 下载整个文件；都写锁文件 |
| [registry.json](registry.json) | 候选登记：分类来源、用途、许可判定、媒体地址、时长与分辨率 |

Wikimedia 的接口礼节：User-Agent 带运维者联系方式（`COMMONS_USER_AGENT`）；请求串行，间隔 3 秒（`COMMONS_PAUSE_S`）；遇到 429 先按服务器给的 Retry-After 等，没给就等 60 秒、每次加倍，同一请求最多等三次，仍是 429 就停下。User-Agent 在重试之间不变。传输用 curl：2026-12-06 同一 User-Agent 下 Python urllib 得到 429、curl 得到 200。

```sh
export COMMONS_USER_AGENT="EvalMaterialFetcher/0.1 (https://github.com/dengxianghua888-ops/reel-scribe)"
python3 evals/materials/fetch.py discover "Category:Videos in Standard Mandarin" --depth 1 --use E6-R0.11 E7 zh-cut-truth \
    --registry evals/materials/registry.json
python3 evals/materials/fetch.py check --registry evals/materials/registry.json
python3 evals/materials/fetch.py openings --registry evals/materials/registry.json --cache ~/eval-media --seconds 60 \
    --lock evals/materials/materials.lock.json
```

云端会话的 User-Agent 联系方式用本仓库的公开地址（运维者同意，2026-12-06）；不用个人邮箱。

<!-- status:start -->
现状：见下次更新。
<!-- status:end -->
