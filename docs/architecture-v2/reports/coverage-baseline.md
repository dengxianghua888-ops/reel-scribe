# 覆盖率基线（工作包 R1.16）

逐模块数字在 [`coverage-baseline.json`](coverage-baseline.json)（`coverage-baseline/1`：每个模块的语句数、未覆盖数和百分比，另有按目录的合计）。本页只摘要，数字以 JSON 为准。

## 怎么得到的

- 时间与环境：2026-12-08，提交 `6da2666`，Python 3.13、coverage 7.6.10，在 Linux 上跑 CI `runtime-and-packages` 任务的七个测试目录。结果 2,090 个通过、3 个跳过，用时 42 分钟。
- 统计口径：行覆盖。统计 `runtime/`、`evals/`、`scripts/`、`tools/` 四个目录，不含测试和 `node_modules`，共 122 个文件。
- 子进程计入，包括 `python -I` 启动的，以及环境变量只留下 PATH 的。做法是 `scripts/coverage_baseline.py run` 建一个能看到已装包的虚拟环境，在里面放一个 `.pth` 钩子，然后用这个环境的解释器跑 pytest。
- 打包测试在临时副本上运行脚本，这部分也计入，记到对应的仓库文件上：
  - 副本还在的，要和仓库文件逐字节相同才计入，本次 131 个；
  - 运行结束前副本已删除的，只能按路径对应，单独计数，本次 10 个；
  - 内容不同的副本不计入，本次 0 个。
- 生成这份基线时取消了一条测试：`test_the_recorded_baseline_is_well_formed`。它检查的就是本文件，首次生成时文件还不存在。
- **CI 首次记录（提交 `392ae97`）全部为 83.3%，比本地低 0.4 个百分点。** 原因是 CI 没装几样可选依赖，16 条测试被跳过（本地只跳过 3 条）：
  - HyperFrames 渲染器：跳过 `html_render`、`component_render` 和部分风格测试；
  - scipy；
  - OpenCV：跳过 E7 片段测试。

  如果拿本地基线去比，CI 每次都会在 `style_apply`（89.5% 对 90.0%）和 `style_route`（95.0% 对 95.4%）上报警告。所以基线改用 CI 的记录：CI 任务把 `coverage.json` 打进日志，下一次记录出来后替换本页的 JSON 和数字。本地这份留作参考，它包含可选依赖覆盖到的部分。

## 总体

| 范围 | 语句 | 未覆盖 | 覆盖率 | 12-08 首次统计（09 章 §一） |
|---|---:|---:|---:|---:|
| 全部 | 21,739 | 3,541 | 83.7% | 78% |
| `runtime/` | 15,479 | 2,247 | 85.5% | 82% |
| `evals/` | 2,757 | 518 | 81.2% | 80% |
| `scripts/` | 2,073 | 448 | 78.4% | 46% |
| `tools/` | 1,430 | 328 | 77.1% | 77% |

与首次统计的差别有两个来源：

- **统计口径。** 打包测试的副本和 `-I` 子进程现在计入，所以 `scripts/` 从 46% 升到 78%。例如：
  - `build_portable_bundle.py` 从 0 升到 86%；
  - `install_doctor.py` 从 0 升到 80%；
  - `packaging_common.py` 从 39% 升到 88%。
- **R0.21 补的 10 条测试。** 首次统计时覆盖率为 0 的五个模块现在都有覆盖：
  - `caption_ops` 100%；
  - `cue_ops` 100%；
  - `localization_ops` 84%；
  - `highlight_ops` 81%；
  - `multicam_ops` 76%。

## 阶段 1 要改的模块

阶段 1 改动这些模块后，覆盖率不应低于下表。CI 只记录、不拦截；低于基线时，CI 在该文件上加一条警告注释。

| 模块 | 语句 | 覆盖率 |
|---|---:|---:|
| `runtime/write_channel.py`（写入通道） | 1,234 | 88.2% |
| `runtime/tool_groups.py`（工具组） | 681 | 84.9% |
| `runtime/work_ops.py`（作品操作） | 520 | 87.7% |
| `runtime/editing_runtime.py` | 1,103 | 80.6% |
| `runtime/style_pack_compile.py`（风格包编译） | 311 | 92.9% |
| `runtime/style_route.py`（风格路由） | 218 | 95.4% |
| `runtime/style_apply.py`（风格计划落地） | 190 | 90.0% |

## 仍为 0 或偏低

- 覆盖率为 0 的有 4 个：
  - `runtime/delivery_ops.py`、`runtime/host_bridge.py`：运行入口会把 `work-delivery`、`host-bridge` 两个操作分派给它们，但注册表里没有这两个原子，本仓库也没有测试调用；
  - `scripts/build_film_recovery_bundle.py`、`scripts/recover_film_workspace.py`：影视包的恢复工具。它们由影视包自己的测试（CI 的 `test` 任务）覆盖，不在本统计的测试目录里。
- 低于 50% 的有 4 个：
  - `runtime/vorbis_group_clock.py` 21.2%；
  - `runtime/text_model_interface.py` 34.6%；
  - `tools/editor-adapters/blender_caption_candidate.py` 44.5%（需要 Blender 的部分在 CI 里不跑）；
  - `scripts/resource_edges.py` 47.1%。

这些模块按 09 章的原则处理：改到时才补测试，不单独排期。

## 复跑与比较

```bash
python3 scripts/coverage_baseline.py run --out <新目录>          # 默认跑 CI 的七个测试目录；-- 之后可换成别的 pytest 参数
python3 scripts/coverage_baseline.py compare <新目录>/coverage.json   # 列出低于基线的模块；--strict 时阶段 1 模块下降则退出 1
```

CI 的 `coverage-record` 任务在每次分支推送时跑一遍，上传 `coverage.json` 和比较结果。拉取请求不重复跑。

基线只在有意为之时更新，例如阶段 1 放行后。更新方法：用 `run` 生成新文件，替换 `coverage-baseline.json`，再在下面记一行。

## 记录

| 日期 | 提交 | 环境 | 全部 | 说明 |
|---|---|---|---:|---|
| 2026-12-08 | `6da2666` | 本地 Linux，Python 3.13 | 83.7% | 首次基线 |
| 2026-12-08 | `392ae97` | CI ubuntu-latest，Python 3.12，无 HyperFrames、scipy、OpenCV | 83.3% | CI 首次记录，2,081 个通过、16 个跳过，用时 36 分钟；与本地的差别全在上述可选依赖 |
