# 评测批跑骨架（H4）

[run.py](run.py) 按运行清单（`eval-run-manifest/1`）把每个“任务 × 组别 × 重复”放进独立的工作目录运行：

- 每次运行都从冻结的初态目录复制一份，初态以 `tree_sha256` 固定，运行前后都核对，变了就失败；
- 每次运行有自己的缓存、临时与家目录，不共享历史；
- 通过你配置的宿主命令运行（例如通用编码 Agent 的无界面模式），命令里可用 `{workdir}` `{prompt_file}` `{arm}` `{task}` `{repeat}`；
- 每次尝试都写进 `runs.jsonl`（`eval-run-record/1`），超时、宿主报错、无法启动都留在分母里；
- token 与调用数只在宿主于标准输出最后一行给出 `{"usage": {...}}` 时记录，否则记 `NOT_RECORDED`，不按零计；
- 不判分：`verdict` 留空，由预注册写明的判定步骤另行填写。

```sh
python3 evals/harness/run.py --hash-state path/to/initial-state   # 取初态的 tree_sha256
python3 evals/harness/run.py manifest.json --out runs/E1-2026-12-14
```

清单字段见 `run.py` 开头的说明；测试见 `tests/evaluation_cases/test_eval_harness.py`。还没做的：按宿主读取 token 的适配（E0 需要），以及把判定结果写回 `verdict` 的步骤。
