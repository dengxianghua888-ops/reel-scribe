# 评测素材：公开来源

E6 的首段素材（R0.11）、E7 的片段与 `zh-cut-truth` 都只用公开语料（[12 章](../../docs/multi-style/12-open-evaluation.md) R1）。规则：

- 许可只接受 CC0、公有领域、CC BY 与 CC BY-SA；带 NC（非商业）或 ND（禁止演绎）条件的、没写许可的，一律不用。逐个文件核对，不按分类推断。
- 媒体不进仓库：仓库只放候选登记、获取脚本与锁文件（URL、许可、作者、SHA-256、截取区间）；媒体下载到本地缓存。
- 用到的每个文件都写署名与改动说明，沿用本库的材料级通知做法。

| 文件 | 做什么 |
| --- | --- |
| [fetch.py](fetch.py) | `discover` 列出分类（含子分类，`--depth` 控制层数）里的视频，`check` 按 Commons 元数据判许可（每次请求查 50 个），`openings` 只下载文件开头一段并切出首段（E6 R0.11 用），`fetch` 下载整个文件；都写锁文件 |
| [select_materials.py](select_materials.py) | `units` 从锁文件按名次取 E6 单元：核对通过、未被核对排除、没有硬字幕、每段录制一条，且同一机构不超过一半（按机构计，超出的按名次靠后的不入选；[resources.md](../resources.md) §四 来源构成）。`review-sheet` 为每条通过的首段出一张 5 帧缩略图和一张核对表，`apply-review` 把填好的核对表写回锁文件。核对表除人物与覆盖标签外有三列画面项：硬字幕、台标、记者提问或资料画面，填 yes / no（或 是 / 否），标 ok 的行三项必填。`shortlist` 按 §四 选 E6 首段候选：许可只要 CC0、公有领域、CC BY；1–10 分钟；单人讲述；排除题材；同一录制只算一条，同一议程轨里不同讲题的演讲各算一条；每个来源设上限；人物层面待组织者核对。`--max-seconds` 放宽时长上限，即补充渠道 ①，长于 10 分钟的标 `channel: long-talk-opening`，仍只用开头 60 秒。`verify` 在下载的首段上核对正脸占比与人声占比 |
| [self_recorded.py](self_recorded.py) | 补充渠道 ②（自录口播）：`template` 写空的 `intake.csv`，`intake` 把组织者收来的原始录制截成同样的 60 秒首段并写进仓库外的私有锁副本（`channel: self-recorded`，只记同意书编号、哈希与分层标签，不记姓名和原文件名），`withdraw` 处理撤回同意。录制与入库步骤见 [self-recording.md](self-recording.md) |
| [registry.json](registry.json) | 候选登记：分类来源、用途、许可判定、媒体地址、时长与分辨率、短名单名次 |

Wikimedia 的接口礼节：User-Agent 带运维者联系方式（`COMMONS_USER_AGENT`）；请求串行，间隔 3 秒（`COMMONS_PAUSE_S`）；遇到 429 先按服务器给的 Retry-After 等，没给就等 60 秒、每次加倍，同一请求最多等三次，仍是 429 就停下。User-Agent 在重试之间不变。传输用 curl：2026-12-06 同一 User-Agent 下 Python urllib 得到 429、curl 得到 200。

```sh
export COMMONS_USER_AGENT="EvalMaterialFetcher/0.1 (https://github.com/dengxianghua888-ops/reel-scribe)"
python3 evals/materials/fetch.py discover "Category:Videos in Standard Mandarin" --depth 1 --use E6-R0.11 E7 zh-cut-truth \
    --registry evals/materials/registry.json
python3 evals/materials/fetch.py check --registry evals/materials/registry.json
python3 evals/materials/select_materials.py shortlist --registry evals/materials/registry.json --tag E6-R0.11 --per-source 60
python3 evals/materials/fetch.py openings --registry evals/materials/registry.json --cache ~/eval-media --seconds 60 \
    --limit 36 --lock evals/materials/materials.lock.json
python3 evals/materials/select_materials.py verify --lock evals/materials/materials.lock.json --cache ~/eval-media
python3 evals/materials/select_materials.py units --lock evals/materials/materials.lock.json
python3 evals/materials/select_materials.py review-sheet --lock evals/materials/materials.lock.json --cache ~/eval-media --out ~/eval-media/review
#   填好 ~/eval-media/review/review.csv（review 填 ok、excluded 或 pending；excluded 要写理由；
#   ok 的行 hard_subtitles、station_logo、interviewer_or_broll 填 yes 或 no）后：
python3 evals/materials/select_materials.py apply-review --lock evals/materials/materials.lock.json --csv ~/eval-media/review/review.csv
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
| E6 首段短名单（`select_materials.py`，[resources.md](../resources.md) §四） | 合格 90 条（满足 R0.11“候选不少于 90 条且许可已核”）；淘汰原因：不是单人讲述 1,061、题材排除 942、时长 402、BY-SA 27、分辨率 15、同一录制 1。每个来源分类最多 60 条，入短名单 63 条，时长 62–530 秒，均值 217 秒；人物层面的核对（未获授权的公众人物、未成年人）与覆盖标签待组织者 |
| 下载首段 | 2026-12-07 在本地网络补下载 41 条，累计下载 89 条，核对通过 46 条、未通过 43 条（正脸占比低于 0.6 共 43 条，人声占比低于 0.6 共 0 条）。60 秒首段 MP4 共 1,407,925,047 字节，锁文件记录的源首段共 2,457,961,546 字节。 |
| 短名单补全与重复（2026-12-07） | 同一录制的判定改为忽略开头日期、标点与空格后，短名单里发现两对重复上传（commons-2077 与 2078、1079 与 1137），名次靠后的标 `duplicate_of`；`shortlist --extend` 保留已有名次 1–63，把其余合格候选按种子顺序接在 64–89 |
| E6 单元（`select_materials.py units`） | 按名次从 46 条通过核对的首段中排除 2 条重复录制，保留 **44 个单元**，全部待人物核对。 |
| 来源规则（2026-12-08） | 44 个单元里中国新闻社（含中新网、China News Service）39 条，美国之音 4 条，台傳媒 1 条。按同一机构不超过一半重跑 `units`，只剩 **10 个单元**（中国新闻社 5、美国之音 4、台傳媒 1），其余 34 条中国新闻社单元暂不入选。锁文件里的 `e6` 字段仍是旧规则下的结果，没有重写，因为 E6 素材准备正按 44 条转写，转写和观察结果以后可以复用。人物核对写回时会一并重跑，新规则在那一步生效 |
| 补充渠道 ①（2026-12-08） | `shortlist --extend --max-seconds 3600` 把 8 条长视频接在名次 90–97：7 条 COSCUP 2022 演讲（Wikidata Taiwan，CC BY 4.0），1 条美国之音专访（公有领域）；另有 2 条政治题材，题材排除补上人名后不再入选。整个登记里不属于中国新闻社的合格录制共 18 条：已下载的 10 条只有 5 条通过正脸与人声核对，加上新增的 8 条，即使全部通过，单元上限也只有 26 条（两边各 13），远低于 E6 第一段需要的 72 条（3 个包 × 24 条）。补充渠道 ②（自录口播）需要现在就开始，见 [09 章](../../docs/architecture-v2/09-iteration-plan.md) §八 |
| 补充渠道 ②（2026-12-08） | 决定现在启用，不等 ① 的核对结果：招募 25–30 人各录一段口播，哪个包先凑够 24 条就先评哪个。录制说明、同意书要点与入库脚本已备好（[self-recording.md](self-recording.md)），2026-12-09 起暂缓：还没有组织者，有人后按说明启动。锁文件里还没有自录条目 |

接下来：下载名次 90–97 的首段并核对（`fetch.py openings --limit 97`，然后 `select_materials.py verify`）；组织者按 [self-recording.md](self-recording.md) 招募录制者、签同意书、收文件，用 `self_recorded.py intake` 写入仓库外的私有锁副本，再对同一副本跑 `verify`；组织者按 `select_materials.py review-sheet` 生成的缩略图与核对表做人物层面核对（未获授权的公众人物、未成年人）并填覆盖标签，`apply-review` 写回后重跑 `units`；之后按 [E6 素材准备](../e6/README.md#素材准备preparepy)转写、建库与分配风格包。组织者和标注员2026-12-09 起暂缓，涉及组织者的两步（自录、人物核对）等有人后再做，其余照常。

当前计数（由 `scripts/check_counts.py` 对照锁文件与登记核对，CI 执行）：登记候选 2,538<!--#materials.candidates--> 条，E6 短名单 97<!--#materials.e6-shortlist--> 条；锁文件里首段 89<!--#materials.lock-files--> 条，核对通过 46<!--#materials.verified--> 条；锁文件记为 E6 单元的 44<!--#materials.e6-units--> 个，按来源规则重算为 10<!--#materials.e6-units-source-rules--> 个，重跑 `units` 后两者一致。
<!-- status:end -->
