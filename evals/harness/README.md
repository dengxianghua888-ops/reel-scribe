# 评测批跑骨架（H4）

[run.py](run.py) 按运行清单（`eval-run-manifest/1`）把每个“任务 × 组别 × 重复”放进独立的工作目录运行：

- 每次运行都从冻结的初态目录复制一份，初态以 `tree_sha256` 固定，运行前后都核对，变了就失败；
- 每次运行有自己的缓存、临时与家目录，不共享历史；
- 通过你配置的宿主命令运行（例如通用编码 Agent 的无界面模式），命令里可用 `{workdir}` `{run_dir}` `{prompt_file}` `{arm}` `{task}` `{repeat}` `{manifest_dir}`；命令在工作目录里执行，仓库文件用 `{manifest_dir}` 引用；
- 可选的 `host.setup` 在宿主之前运行，用来现场生成每次运行的状态（如带历史的本地作品），参照文件可写到工作目录之外的 `{run_dir}`；失败记 `setup-error`，留在分母里；
- 每次尝试都写进 `runs.jsonl`（`eval-run-record/1`），超时、宿主报错、无法启动都留在分母里；
- token、轮数、工具调用数与金额按 `host.usage` 从宿主输出读取：`codex-jsonl`（Codex `exec --json`）、`claude-json`（Claude Code `-p --output-format json` 或 `stream-json`）、`stdout-json`（通用）；读不到的记 `NOT_RECORDED`，不按零计。各字段的来源与核对状态见 [../telemetry.md](../telemetry.md)；
- 按轮跑：所有任务与组别各 1 次，再来下一轮；同一轮里哪一组先跑随任务轮换，所以在一轮结束处停下的数据仍然对称。`--rounds 1` 只跑第一轮；
- 清单可写 `stop`：累计 token 超过 `max_tokens`，或连续 `faults` 次 `setup-error`、`host-error`、`crash`、`timeout` 就停；审批被拒、MCP 服务没连上（记在 `fault`）出现一次就停；
- `--resume` 接着跑被停下或中断的批次，清单除 `stop` 外必须没变。触发停止的失败运行移到 `set-aside.jsonl` 并重跑，超时除外；中断时没记录的那次移到 `interrupted/`；
- `--only T01` 只跑指定任务，用于正式开跑前的空跑；
- 不判分：`verdict` 留空，由预注册写明的判定步骤另行写成判定文件。

```sh
python3 evals/harness/run.py --hash-state path/to/initial-state   # 取初态的 tree_sha256
python3 evals/harness/run.py manifest.json --out runs/E1-2026-12-14
```

判定写成 `eval-verdict/1`（每次运行一条：是否通过、锁定对象是否被改动、失败归类）后，用 [summarize.py](summarize.py) 汇总：每组的尝试数与状态分布、通过率（全部尝试都在分母里，缺判定的单列）、按任务的 pass@k 与 pass^k、锁定对象违规次数及违规率的 95% 上界（Clopper–Pearson）、失败归类分布，以及 token、调用数、时长的汇总（`NOT_RECORDED` 单列）。

```sh
python3 evals/harness/summarize.py runs/E2-2027-02-01/runs.jsonl --verdicts verdicts.jsonl
```

清单字段见 `run.py` 开头的说明；测试见 `tests/evaluation_cases/test_eval_harness.py`。E2、E5 的宿主命令是 [codex_host.py](codex_host.py) 与 [claude_host.py](claude_host.py)，参数相同，用法见 [E2 预注册](../prereg/E2.md) §2。各实验的判定步骤按各自的预注册。
