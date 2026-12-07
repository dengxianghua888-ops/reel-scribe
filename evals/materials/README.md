# 评测素材：公开来源

E6 的首段素材（R0.11）、E7 的片段与 `zh-cut-truth` 都只用公开语料（[12 章](../../docs/multi-style/12-open-evaluation.md) R1）。规则：

- 许可只接受 CC0、公有领域、CC BY 与 CC BY-SA；带 NC（非商业）或 ND（禁止演绎）条件的、没写许可的，一律不用。逐个文件核对，不按分类推断。
- 媒体不进仓库：仓库只放候选登记、获取脚本与锁文件（URL、许可、作者、SHA-256、截取区间）；媒体下载到本地缓存。
- 用到的每个文件都写署名与改动说明，沿用本库的材料级通知做法。

| 文件 | 做什么 |
| --- | --- |
| [fetch.py](fetch.py) | `discover` 列出分类（含子分类，`--depth` 控制层数）里的视频，`check` 按 Commons 元数据判许可（每次请求查 50 个），`openings` 只下载文件开头一段并切出首段（E6 R0.11 用），`fetch` 下载整个文件；都写锁文件 |
| [select.py](select.py) | `shortlist` 按 [resources.md](../resources.md) §四 选 E6 首段候选（许可只要 CC0、公有领域、CC BY；1–10 分钟；单人讲述；排除题材；同一录制只算一条；每个来源设上限；人物层面待组织者核对），`verify` 在下载的首段上核对正脸占比与人声占比 |
| [registry.json](registry.json) | 候选登记：分类来源、用途、许可判定、媒体地址、时长与分辨率、短名单名次 |

Wikimedia 的接口礼节：User-Agent 带运维者联系方式（`COMMONS_USER_AGENT`）；请求串行，间隔 3 秒（`COMMONS_PAUSE_S`）；遇到 429 先按服务器给的 Retry-After 等，没给就等 60 秒、每次加倍，同一请求最多等三次，仍是 429 就停下。User-Agent 在重试之间不变。传输用 curl：2026-12-06 同一 User-Agent 下 Python urllib 得到 429、curl 得到 200。

```sh
export COMMONS_USER_AGENT="EvalMaterialFetcher/0.1 (https://github.com/dengxianghua888-ops/reel-scribe)"
python3 evals/materials/fetch.py discover "Category:Videos in Standard Mandarin" --depth 1 --use E6-R0.11 E7 zh-cut-truth \
    --registry evals/materials/registry.json
python3 evals/materials/fetch.py check --registry evals/materials/registry.json
python3 evals/materials/select.py shortlist --registry evals/materials/registry.json --tag E6-R0.11 --per-source 60
python3 evals/materials/fetch.py openings --registry evals/materials/registry.json --cache ~/eval-media --seconds 60 \
    --limit 36 --lock evals/materials/materials.lock.json
python3 evals/materials/select.py verify --lock evals/materials/materials.lock.json --cache ~/eval-media
python3 evals/e7/clips.py --lock evals/materials/materials.lock.json --cache ~/eval-media --out ~/eval-media/e7-clips \
    --config-out ~/eval-media/e7-clean.json
```

云端会话的 User-Agent 联系方式用本仓库的公开地址（运维者同意，2026-12-06）；不用个人邮箱。

<!-- status:start -->
现状（2026-12-07）：

| 步骤 | 结果 |
| --- | --- |
| 遍历分类 | 10 个分类（COSCUP 2022–2024 与 7 个中文视频分类），候选 2,538 条（同名去重后） |
| 许可核对 | 2,538 条全部有许可且在允许范围内：CC BY 3.0 1,819、CC BY 4.0 586、公有领域 105、CC BY-SA 27、CC BY 2.5 1（Commons 本身不收 NC、ND） |
| E6 首段短名单（`select.py`，[resources.md](../resources.md) §四） | 合格 90 条（满足 R0.11“候选不少于 90 条且许可已核”）；淘汰原因：不是单人讲述 1,061、题材排除 942、时长 402、BY-SA 27、分辨率 15、同一录制 1。每个来源分类最多 60 条，入短名单 63 条，时长 62–530 秒，均值 217 秒；人物层面的核对（未获授权的公众人物、未成年人）与覆盖标签待组织者 |
| 下载首段 | **未取到**：upload.wikimedia.org 对本云端出口的原文件与转码文件一律返回 429，页面写明“请联系 noc@wikimedia.org 商量干扰更小的方式”；按 Retry-After 等过三次 600 秒仍是 429。脚本遇到这一页即停（`MEDIA_BLOCKED`），不在别的地址或方式上重试 |

接下来二选一：在另一网络（运维者自己的机器）上跑 `openings` 与 `select.py verify`，约 36 条 × 10–25 MB；或由运维者写信给 noc@wikimedia.org 说明用途、数量与节奏，商定后再在云端跑。短名单与锁文件格式不变，两种方式的结果相同。
<!-- status:end --><!-- status:end -->
