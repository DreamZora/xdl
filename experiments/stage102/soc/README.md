# 双核 DMA 报告复测

从主工作树根运行。需 Python 3.11+、Git、Clang 与 LLVM（含 `ld.lld-21`、`llvm-objcopy`）、Icarus Verilog、vvp 和本次要验的 `xumi`。外部 [UART RTL](external/README.md) 和 [PicoRV32](../../rv32/README.md) 仅在首次准备时下载，保留各自的许可文件。已有对应修订的干净副本时，跳过该项目的准备步骤。

```sh
set -e
git clone https://github.com/alexforencich/verilog-uart.git .worktrees/upstream/verilog-uart-1b867e53
git -C .worktrees/upstream/verilog-uart-1b867e53 checkout --detach 1b867e53af738e4a8bc7c839ca2f1c07f40382dc
git clone https://github.com/YosysHQ/picorv32.git .worktrees/upstream/picorv32-ef203c2b
git -C .worktrees/upstream/picorv32-ef203c2b checkout --detach ef203c2b0a3fb793280f5114941416c425c5b461
```

每次验收生成两份独立 ELF。解释器使用整机调试口，导出 Verilog 时关闭调试口，直接接外部 UART 和接收端 CPU。回放在临时目录中完成。

```sh
python3 -m experiments.stage102.soc --compiler target/release/xumi \
    --uart .worktrees/upstream/verilog-uart-1b867e53 --pico .worktrees/upstream/picorv32-ef203c2b
```

## 单独拿出发送端

下面把带缓存的固件、四个库和顶层源码导出到新目录。生成后编译只需 `xumi`。关缓存时改用 `"off"`。命令中的路径都相对于该目录。

```sh
project=$(mktemp -d)
python3 - "$project" <<'PY'
from pathlib import Path
import sys
from experiments.stage102.soc.project import build, materialize
work = Path(sys.argv[1])
materialize(work/"design", "handoff", build(work), debug=False)
PY
compiler=$(realpath target/release/xumi)
(cd "$project/design" && "$compiler" station.xum \
    --library-root packages/processor --library-root packages/fabric \
    --library-root packages/devices --library-root packages/link \
    --image CODE=code.hex --image DATA=data.hex --emit v -o station.v)
```

[验收报告](../../../docs/stage-102-soc.md)说明数字模型、实际读回、停顿和复位的判据。上游接收节点只参与独立验证。
