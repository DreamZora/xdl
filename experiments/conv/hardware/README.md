# N3 分块卷积的硬件复核

[执行器](__init__.py)按目标独立调用 Rust，清空编译器进程的 PATH。Icarus 分别用 Verilog-2001 和 SystemVerilog 模式解析原始 RTL。两种直接输出由 Yosys 读回，转成 Verilog 供 Icarus 重放。四路综合都从原始设计启动，使用 `synth -top Conv -flatten -noabc`。检查组合环、残留存储、锁存器和端口宽度。[逐拍测试台](../../stage8b/system_hw/bench.py)核对每个输出的沿前和沿后位串，跳过首次同步复位前的未定义值。出现未知位、漏拍或错值时报告首个失配。

从仓库根运行，结构单测仅需 Python 3.10+。以下短测还需 Rust release、Icarus 和 Yosys。短测只重放一层，完整输入将 `quick=True` 改为 `quick=False`。

```sh
python3 -m unittest experiments.conv.hardware.test_hardware
cargo build --release --locked
python3 - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from experiments.conv.hardware import replay
from experiments.conv.oracle import corpus
from experiments.conv.project import INPUTS, OUTPUTS, materialize

rows, _ = corpus(quick=True)
with TemporaryDirectory() as tmp:
    work = Path(tmp)
    command = materialize(work, Path("target/release/xumi"))
    for target in ("sv", "v", "rtlil", "gates"):
        print(target, replay(work, command, target, INPUTS, OUTPUTS, rows))
PY
```

## 存储与层次

[结构检查](structure.py)复用[同步阵列](../../tiny_tpu/sync/README.md)的状态、接线与 16 个 PE 的相邻关系判据。按位检查两个操作数、四个 128 位累加器与结果槽的连接。核对 12 个定义、44 个子实例的实际层次。端口观察值由 [TileQueue](../../../examples/conv/TileQueue.xum) 驱动。

- 双 RTL 经 `proc; memory_share; memory_collect; opt_clean` 读回，清除无用的临时写口寄存器。两种直接输出在综合前保留导出的结构。双 RTL 与字级各有 8 个独立 2 × 32 位未初始化存储，每个均为组合读、上升沿写的 1R1W。读地址连到 `rd_slot`。检查写地址连到 `wr_slot`，允许在禁止写入时由共用同一选择信号的选择器产生 X。
- 直接门级逐字找回 16 个物理槽，检查 512 位独立、无初值、正沿使能触发器及读选择器的两路字序。结构计数按实际实例数展开。每种格式综合前均为 3,128 位状态，直接门级将 512 位存储计入触发器，其余格式单列。不同抽象层的单元数不能直接比较。

## 综合后的状态差异

[状态探针](probe.py)分别在默认选项和附加 `-nofsm` 时重新综合，按连接到 Q 的实际位编号计数。禁用状态机重编码只用于核实结构差异。器件映射、物理面积、时序与任意输入等价均未验证。

```sh
python3 -m experiments.conv.hardware.probe --compiler target/release/xumi
```

在 `036f102` 的卷积设计上使用 Yosys 0.52。[读回结果](probe.json)中的原始文件 SHA-256 与 2,236 拍短测各自一致。下表比较每个目标默认结果与关闭重编码的结果。

| 格式 | 总触发器 | 控制器 phase | queue.front | 额外读地址位 | 其他 |
| --- | ---: | ---: | ---: | ---: | ---: |
| SV、V 各自 | 3,032 → 3,030 | 4 → 2 | 1 | 1 | 3,026 |
| 字级 RTLIL | 3,030 → 3,030 | 2 → 2 | 1 | 1 | 3,026 |
| 通用门级 | 3,029 → 3,029 | 2 → 2 | 1 | 0 | 3,026 |

双 RTL 的 `core.ctrl.phase` 重编码占四位，关闭后只保留原状态码的两个有效位。三路保留存储口的目标都在 `queue.front` 之外留下一个独立的 `$\queue.act0$rdreg[0]$q`。这项差异在关闭状态机重编码后仍存在。门级直接展开，读口由组合选择器实现。
