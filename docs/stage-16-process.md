# 16 外部工具失败与重放

[12a 的 F23](stage-12a.md) 已接入 N4a 与 N4b 共用的 [Yosys 和 Icarus 编译](../experiments/n4a/hardware/build.py)、[门分组](../experiments/n4a/hardware/pack.py)和 [vvp 逐拍核对](../experiments/n4a/hardware/bench.py)。每条命令隔离输入，失败保留现场并停止当前路径，不自动重试。历史报告原样保留。

| 原记录 | 保留的事实与未决项 |
| --- | --- |
| [N4a](../experiments/n4a/hardware/README.md#icarus-重放方法) | Icarus 独立解析原始逐位图超过 900 秒，缺失成本仍留空。分组后的图通过独立反展开检查和回放，原解析没有通过 |
| [N4b](../experiments/n4b/hardware/README.md) | `irq_retry` 的 vvp 曾收到 SIGSEGV。相同网表与测试台在栈软限额 8 MiB 改为 128 MiB 后完成 10,746 拍。原因未确定 |
| [N5](../experiments/n5/storage/README.md) | 初次展开网表编译超过 30 秒，另有一次 Yosys 以信号 11 退出。原失败不计入功能故障命中。后续子 shell 的栈调整和成功重跑均不证明原因 |

## 如何判断

[最小反例](../experiments/process_review/test_evidence.py)在 Icarus 12.0 上同时得到 `ERROR: tb.v:…`、`PASS` 和进程退出码 0。Yosys 未执行导出命令时，旧目录中的同名报告仍然存在。两者都可能让只看退出码或文件存在性的流程误判。

[执行器](../xumi_tools/process/__init__.py)要求明确给出输入名单与记录目录。每次单独保存输入字节和 SHA-256，再复制到空工作目录执行。检查返回码、两个日志、必需输出和可选的完整 stdout。检查通过后才向调用者交付文件。状态和原始观测分开保存。

| 状态 | 证据 |
| --- | --- |
| `ok` | 预先声明的进程与产物检查通过。电路功能仍需各工程的独立判据 |
| `diagnostic` | 在 stdout 或 stderr 发现已识别的错误行，如 `ERROR:`、`FATAL:`、`syntax error`。即使退出码 0 也失败 |
| `launch_error`、`exit_error` | 启动失败，或非零退出且无更具体的失败证据 |
| `timeout`、`cancelled`、`orphan` | 到达时限、收到中断，或驱动退出后仍有子进程。超时清理造成的 SIGKILL 仍归为超时 |
| `signal` | 直接子进程因信号终止。GNU time 包装时还须有独立信号记录与退出码匹配，单独 `exit(139)` 按普通退出处理 |
| `missing_output`、`invalid_output` | 缺文件、空文件、符号链接或缺必需文本，或完整输出与约定不同。N4 保留第一个失配样本、相位、信号和位值 |

每次调用启动独立的 [Linux 监护进程](../xumi_tools/process/_supervisor.py)。工具单独建会话。超时终止进程组，监护进程作为子收割者回收被遗留或另建会话的后代。并发任务各自等待自己的子进程。上级退出时内核通知监护进程清理。需要 Linux 与可读的 procfs，只供可信命令和可信本地记录使用。工作目录隔离不限制命令访问主机其他位置。

## 重跑与复核

N4 在 `target/n4-process/attempt-…` 下保留失败的输入、工作产物、原始日志、`request.json`、`observation.json` 和 `result.json`。成功的临时副本清理，原工程报告流程不变。显式调用 `execute` 可同时保留成功和失败。重跑检查输入及记录的可执行文件摘要，向同级新目录写结果并关联旧记录，不修改原记录。工具间接加载的库和整个环境没有打包。栈限额只记录，不自动改动。

以下命令可在仓库根目录独立复核一次超时及同输入成功重跑。

```sh
record=$(python3 - <<'PY'
from xumi_tools.process import execute
import sys
trial = execute(".", sys.executable, "-c", "import time; time.sleep(.25); print('PASS')",
                records="target/process-review", inputs=(), timeout=.05, expected_stdout="PASS")
assert trial.status == "timeout"
print(trial.directory)
PY
)
python3 -m xumi_tools.process "$record" --timeout 5
```

完整测试需 Linux、GNU time、Icarus、vvp、Yosys 与 Xumi。此次用 Python 3.14.4、Icarus 12.0、Yosys 0.52、XDL 0.6.0，冻结二进制 SHA-256 为 `86616c44124b1c0c820d260913182ef73a1aecfe1633dbf60ae38d7e0201af2f`。

```sh
cargo build --release --locked
XUMI_COMPILER=target/release/xumi python3 -m unittest discover -s experiments/process_review -t . -v
python3 -m unittest discover -s experiments/n4a/hardware -t .
python3 -m unittest discover -s experiments/n4b/hardware -t .
python3 -m experiments.n4a.hardware --check
python3 -m experiments.n4b.hardware --check
```

- [12 项新测试](../experiments/process_review/)通过，无跳过。包括真实的错误加成功标志、Yosys 正常和缺报告、普通退出和信号、超时、主动中断、并发回收与拒绝改动过的快照。
- [小型工程](../experiments/process_review/test_replay.py)使用 N4 共用执行器，SV、Verilog、字级和门级 RTLIL 在综合前后均完成三拍回放。把位索引从 0 改为 1，首次和保存后重跑均在第 2 拍沿后得到 `value` 应为 1、实际 0。
- N4a、N4b 的原有 12 项和 2 项测试通过，分别离线核对 1 份和 4 份归档。本阶段未重跑两套完整长轨迹。[第 18 阶段](stage-18.md)随后按 8 MiB 栈软限额重跑 N4b 的 SV 中断重试，未复现历史崩溃。N5 独立运行、Xumi 编译与版本查询沿用旧入口。新增的复制、摘要与监护开销包含在对应调用的墙钟时间内，不能直接与旧档推算工具性能变化。

可追溯提交为最小复现 `25d2d24e41c0`、进程隔离 `6703a481a7a2`、N4 接入 `53987fe8704a` 及中断与包装器检查 `5c1c83b45774`。
