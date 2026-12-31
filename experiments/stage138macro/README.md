# 复测单块双写 RAM

[测试台](quicklogic/bench.sv)同时驱动 [Xumi 双口表](../stage132/physical/dual_port.xum)生成的 Verilog、[外部 RTL](../stage132/physical/macro/xc7_pair.v) 和由该外部 RTL 映射的 QuickLogic 网表。模块名 `xc7_pair` 沿用原工程，映射目标由[包内脚本](quicklogic/map.ys)指定。结果和失效条件见[第 138 阶段硬宏验证](../../docs/stage-138-macro.md)。

从仓库根运行，需要 Linux、单个 `xumi`、Yosys 0.52（含同目录 ABC）与 Icarus 12.0。将 `share` 设为该 Yosys 的数据目录。审阅[任务清单](quicklogic/package.toml)、输入和工具后再使用 `--trust`。

```sh
x=target/release/xumi
src=experiments/stage132/physical
share=${XUMI_ICE_ROOT:-/usr}/share/yosys
q=$share/quicklogic/qlf_k6n10f
w=$(mktemp -d)
set -- extensions --extension experiments/stage138macro/quicklogic
"$x" "$@" --write-lock "$w/package.lock"
set -- "$@" --run quicklogic.dual_port:replay --locked "$w/package.lock" --trust \
  --input "source=$src/dual_port.xum" --input "rtl=$src/macro/xc7_pair.v" \
  --tool "yosys=$(command -v yosys)" --tool "iverilog=$(command -v iverilog)" \
  --tool "vvp=$(command -v vvp)" --input "cells=$q/cells_sim.v" \
  --input "brams=$q/brams_sim.v" --input "fifo=$q/TDP18K_FIFO.v" \
  --input "sram=$q/sram1024x18_mem.v" --input "ctl=$q/ufifo_ctl.v" \
  --input "simlib=$share/simlib.v" --out "$w/checked"
"$x" "$@"
cat "$w/checked/physical.txt"
"$x" "$@" --check
```

查看 `mapped.json` 和 `mapped.v` 中的 `mapped_pair`、`logical.v` 中的 `dual_port`，用 `events.jsonl` 单独回放解释器。成功时 `physical.txt` 报告 1,012 拍、1,154 笔逻辑写、201 个双写沿、1,540 字节和 882 次宏写；`logical.jsonl` 末行有 2,024 次事件，检查 2,023 次。首个复位沿之前的 `q` 另列。模型在本机显式传入；制锁固定包文件，`--check` 还核对工具、外部输入及产物，再重建。只有 Icarus 的中间文件 `run.vvp` 不要求跨进程字节相同。

[隔离复测](__main__.py)另需宿主 Python 3.11+、bubblewrap、用户命名空间、ldd 和 Debian x86-64 布局的 EDA 工具。在不挂载仓库、Python 和网络的空间中执行任务，核对两类注错、原路径恢复和重建；宿主再按[第 132 阶段字节模型](../stage132/physical/oracle.py)独立比较每条激励和预期。

```sh
python3 -m experiments.stage138macro "$x"
```
