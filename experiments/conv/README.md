# N3 分块卷积

[Conv](../../examples/conv/Conv.xum) 用现有 Xumi 描述双槽缓冲、4×4 计算阵列、四行累加器、独立写回与量化。每次同步复位后计算一层 7×9×3 输入、5 个 3×3 卷积核的有效卷积。外部按[地址表](feed/README.md)提供操作数。测试台按[空间坐标](reference/README.md)重新计算全部输出。设计边界和结果见[阶段报告](../../docs/stage-n3.md)。

## 从仓库根运行

Python 3.10+ 标准库可运行离线测试，重建参考、检查故障位置并交叉核对各归档。短测还需要默认 Rust release。`--quick` 由解释器用两种采样方式跑完整的 `mixed` 层，共 2,236 个上升沿。

```sh
python3 -m unittest discover -s experiments/conv -t .
cargo build --release --locked
python3 -m experiments.conv --quick
```

要直接查看源码或导出 RTL，可选择一个空目录。导出包含 5 个本地模块、由 [N2 派生的同步版本](../tiny_tpu/sync/README.md)与原乘法器共 7 个文件、上游许可、编译参数、仅含输入的 `vectors.jsonl` 和包括沿前、沿后预期的 `expected.jsonl`。省略 `--quick` 可导出五段完整输入，同时执行硬件验证。

```sh
python3 -m experiments.conv --quick --export target/conv-demo
python3 - <<'PY'
import json
from pathlib import Path
import subprocess
work = Path("target/conv-demo")
args = json.loads((work / "args.json").read_text())
xumi = Path("target/release/xumi").resolve()
subprocess.run([xumi, *args, "--emit", "sv", "-o", "Conv.sv"], cwd=work, check=True)
PY
```

在同一目录把 `sv` 和输出文件名换成 `v`、`rtlil` 或 `gates` 对应的格式，即可得到其他三种输出。命令使用相对源码名，以便对照报告中的文件摘要。

## 完整验证

需要 Icarus、vvp、Yosys。编译 LLVM 版需[共享版 LLVM 21](../stage7d/README.md#7d3-进程内-orc)。未安装时可略过第二次构建和 `--orc` 参数，ORC 一项会标为未执行。并发度按内存调整，默认单任务。

```sh
cargo build --release --locked
cargo build --release --locked --features llvm-orc --target-dir target/8b-orc
python3 -m experiments.conv --jobs 4 --orc target/8b-orc/release/xumi \
  --json target/n3/conv-full.json
python3 -m experiments.conv.fault_matrix --jobs 4 --json target/n3/conv-faults.json
```

1. [主命令](__main__.py)用 `--sim` 和 `--events --known-bits` 验证 6,770 拍，另按真实握手重建输入、发射和输出。若给出 `--orc`，检查含存储的工程在首拍前明确报 `E_TARGET`。检查 [4 种输出](hardware/README.md)的结构与综合前后轨迹，并在解释器和原始 SV 上运行 10 个[源码故障](faults.py)。见[整机归档](results.json)。
2. [故障矩阵](fault_matrix.py)逐项重新编译，按 `mixed` 从复位重放至[整机归档](results.json)中的首差。检查四种格式综合前后的拍号、相位、端口、预期与实际位串。提前报错、晚报、未知位、超时和漏检均失败。[矩阵归档](faults.json)绑定上述整机归档的 SHA-256。更换工具后应分别比较版本、结构和结果。
3. [量化器的二态 SAT 证明](quant/README.md)、[同步阵列](../tiny_tpu/sync/README.md)、[逐地址核对](feed/README.md)、[千对冷暖编辑](edits/README.md)和[综合状态追查](hardware/README.md#综合后的状态差异)单独执行。整机轨迹不能替代这些检查。

冷进程测量使用 Linux、GNU time 与默认 release，测量时避免同时运行综合。最后一条只汇总[已有记录](cost.json)。

```sh
mkdir -p target/n3
python3 -m experiments.conv.measure --json target/n3/cost.json
python3 -m experiments.conv.measure --summary experiments/conv/cost.json
```

## 怎样读首差

`clk` 上升沿采样，高有效同步 `rst` 优先并取消在途工作。`before` 表示该沿之前，`after` 表示更新之后。首次复位沿前的值未定义。所有数据按无符号位串传输，有符号量按对应宽度的补码解释。

- 输入在 `valid_in && ready_in` 时消费，每次 `a_in`、`b_in` 各含 4 个字节，低字节为第 0 路。停顿时保持输入。`wr_mask` 是实际银行写入，`rd_mask` 表示本次发射使用的银行。组合读口没有物理读使能。`wr_slot` 和 `rd_slot` 标记各自地址。
- `launch` 时的 `a_tile`、`b_tile` 为行优先、低位在前。`tag` 为下一笔尚未累加的乘积序号，从 0 开始。`raw_done` 拉高后还要等最后一项落入结果寄存器。`commit` 沿前的 `partial` 给出将采样的 16 个 INT32 累加值，第七块同时 `publish`。
- 只有 `valid_out && ready_out` 时按 `out_addr` 接收 `out_sum` 和 `out_value`。地址是元素序号，按块写出，不能假定逐拍递增。`last` 可在停顿时保持，接受末项后 `finished` 保持至复位。测试台检查首尾保护区、重复地址和遗漏。
- [逐拍参考](oracle.py)可定位信号最早变化，[事务检查](audit.py)独立追踪实际握手。例如删掉最后一个 K 块的写回预留，最先发生变化的是第 226 拍沿后的 `ready_in`。只检查最终结果会丢失这个定位线索。
