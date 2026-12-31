# 在同一份 SV 上改宽度、采样级数和标志位置

从仓库根运行。用同一份 [Trial](../hdl_history/Trial.xum) 同时接入 13 位三级和 65 位两级实例。导出只需一个 `xumi`；接收方可以把整个 `history/` 目录搬到没有工程、Python 和 Xumi 的机器上。

```sh
x=target/release/xumi
out=$(mktemp -d)
"$x" export experiments/hdl_history/Trial.xum --format sv --parametric \
    --example experiments/stage171/history_tb.sv --out "$out/history"
(
    cd "$out/history"
    sha256sum -c SHA256SUMS
    iverilog -g2012 -s tb -o ../verify design.sv example.sv
    vvp ../verify
)
```

[测试台](history_tb.sv)同时检查两个实例，正常结束前打印 `PASS: 13-bit and 65-bit histories`。端口宽度和交付延迟随参数改变。下游必须保留完整实参位数；调用方自行窄化后丢掉的高位，模块无法恢复。检查约束失败时用报错中的 `XUMI_INVALID_…_L行_C列` 查 `params.json`，不要给这些标识符提供占位模块。

## 逐档复测

从仓库根运行。给出同一修订的普通版和静态 LLVM ORC 版路径。宿主用 Linux、Python 3.10+、bubblewrap、ldd、Icarus 12（含 vvp）、Yosys 0.52 和 GNU coreutils。沿用[接收端隔离](../stage170/downstream.py)的 Debian x86-64 布局。加 `--baseline` 只重放原有具体特化，供核对旧程序。

```sh
x=target/release/xumi
jit=target/static-orc/x86_64-unknown-linux-gnu/release/xumi
python3 -B -m experiments.stage171 "$x" --jit "$jit"
```

- [输入与判据](contract.md)在参数化输出前登记。[生成端](__main__.py)在独立空间只接触调用方提供的输入和指定程序，逐拍核对两个引擎、四种具体输出，检查错误实参和不支持的 RAM。只在两个程序的输出一致后共用硬件回放。
- [接收端](receiver.py)只接收 RTL 或 RTLIL、独立输入和测试台。对每种参数化设计只取一份 SV，更换例化它的上层。Yosys 检查实际引脚、组合环和触发器位数；Icarus 比较综合前后全部沿前和沿后观察点（第一次复位前除外）。RTLIL 的综合前值由 Yosys 读取后转 Verilog 复验。
- `mix` 两次故障各只改变接收方，先反转标志位置，再把 `flush` 错接成 `flush & en`。收回错误连接后重跑同一预期。额外检查[声明边界](framed.xum)的合法未覆盖配置只提示、违反约束才阻断。九处实参值错误以外，另将派生量 `FRAME` 作为可改参数传入。两种工具须在实例化时报错，不能允许调用方把 `W = 15` 的 16 位接口改回 8 位。

[逐档记录](results.json)来自修订 `4ead3aeb` 的普通版和静态 ORC 版。13 档共 2,259 拍、4,505 个沿前或沿后观察点；参数化 SV 和具体 SV 的触发器位数、组合单元数与最长逻辑级数逐档一致。两路并存时另验 513 个观察点、174 位状态。读 `rejected` 末三组 65 位实参时用无损整数解析器，不要先转为浮点数。
