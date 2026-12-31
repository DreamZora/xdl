# 单路 AHB-Lite 接到 APB 寄存器窗口

## 验收条件

从第 97 阶段的[地址相位](../../stage97/protocols/ahb_lite/README.md)和[APB 端点](../../stage97/protocols/apb/README.md)扩展：把地址握手与下一拍写数据分离，完成读取或写入的同一沿可以交接下一笔地址。APB 每笔仅有一次准备，等待期间命令不动。目标错误或桥内拒绝都必须先给一拍 HREADY=0、HRESP=1，再一拍 HREADY=1、HRESP=1。拒绝的传输不产生目标副作用。同步复位取消在途操作。

- 单主、单返回路径、单时钟、同步高复位；32 位小端，IDLE/NONSEQ、SINGLE、未锁定的特权数据访问。只读整字，以免窄读误清其他字节；允许自然对齐的字节、半字和整字写。桥把低两位转换为 PSTRB，地址向下对齐到字，不截掉高位。每个数据相位都要保持 HWDATA 到完成。
- 使用 `xumi regmap` 从[原面板表](../../stage123/panel.toml)产生真实目标和软件访问接口，再接入[APB 面板](../../stage123/bus/apb_panel.xum)。移动增益偏移后，旧地址必须报错，新地址可读写，桥源码不动。寄存器地址重叠必须在生成之前拒绝。
- 独立主机先按事务计划安排并发地址、等待与取消；按字节核对旧值、同拍硬件置位、写一清零和读清。比较两个原生引擎、双 RTL 与两级 RTLIL 综合前后的沿前和沿后引脚。另用协议监测器检查准备、等待、错误两拍和重放。
- 反例覆盖复用下一地址、别名映射、错误写掩码、等待期间改数据、完成后重复访问和错误缩短。注错后记录首个失配，引擎必须保留正确前缀；撤回后复核相同轨迹。缺库拒绝及修复另验。

## 原生入口

在仓库根指定一个程序和三个库根；`panel.xum`、`panel.h`、`panel.rs` 使用同一份地址表。短例的第 6 拍写入 0xfee，第 11 拍读取；第 17 拍读清 0x44，同沿硬件置位使寄存器保留 0x80。

```sh
x=target/release/xumi
d=experiments/stage151/bridge
b=experiments/stage123
w=$(mktemp -d)
"$x" regmap "$b/panel.toml" --out "$w/regs"
set -- "$d/window.xum" --lib "$w/regs/panel.xum" --lib "$b/bus/apb_panel.xum" \
    --library-root "$d/lib" --library-root "$b/bus/lib" \
    --library-root experiments/stage97/protocols/apb/lib
"$x" "$@" --sim "$d/short.jsonl"
"$x" "$@" --emit sv
```

## 独立复测

从仓库根运行以下命令，`jit` 为[带 LLVM ORC 的构建](../../../docs/stage-7d3.md#使用)。宿主需要 Linux、Python 3.10+、bubblewrap、ldd、readelf、Yosys、Icarus 与 vvp。用 `--simulation-only` 可省略宿主综合与外部回放。操作本身在无 Python、仓库和网络的临时隔离区内执行。

```sh
python3 -m experiments.stage151.bridge "$x" --jit "$jit"
```

按[完整记录](results.json)核对两组地址表及故障，见[时序与成本](../../../docs/stage-151-bridge.md)。要单独检查[桥接监测器](lib/io/monitor.xum)，把只含 `inputs` 的激励交给上述原生命令，将 `--sim "$d/short.jsonl"` 换成 `--verify --sim FILE`；短例未覆盖错误场景，不能用于全部覆盖项验收。
