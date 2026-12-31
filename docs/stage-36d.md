# 36d　保留同步 RAM 读口的掩码旁路

**在同一个 256×16 的 `read_new` 工程上，实验后端把超出 HX1K 容量的实现变成了 1 块 RAM 和 207 个逻辑单元。** 不改 Xumi、时钟和可观察的读延迟。生成代码多了寄存器和读口后的组合路径，因此暂时通过 Cargo 特性 `experimental-ram-forwarding` 单独提供。默认编译器关闭它，语法、标准库与硬件 IR 不变。

## 实现与代价

[原始失败](stage-36c.md)发生在 Yosys 尝试合并读寄存器时。将掩码和数据先与旧字合并，会使旧字同时流向两个组合单元。按[试验约定](../experiments/stage36d/README.md)，[Rust 输出器](../src/rtl/memory.rs)改为在有效读沿一起锁存旧字、写入命中条件、写数据和掩码。在寄存器之后按原来的条件选择和按位运算产生读值。没有用只在已知输入上等价的表达式替换四态逻辑。

- 读关闭时四项同时保持，写口可以独立写入。同步复位清读口并禁止该沿写入，数组保留。无复位时不额外初始化。读口新增的 `old_q`、`hit_q` 回指 Xumi 第 10 行，`data_q`、`mask_q` 回指第 11 行。切换构建后复用旧产物映射会报 `E_STALE_MAP`。
- 只改 SystemVerilog 和 Verilog-2001 的带掩码同步 `read_new`。组合读、读旧字和整字写走原路径。工程签名、IR、时序、字级 RTLIL 和直接门级在本例逐项一致。选择试验版会影响所有符合条件的双 RTL 输出，不按项目、模块或厂商名称选择。
- 原读口锁存 W 位结果，新结构锁存 3W+1 位。W=16 时额外 33 位。IR 资源表仍计算源级状态，实际资源看目标映射。沿后输出要等待组合传播，以下核对沿前和沿后的稳定值。未检查毛刺、同一仿真时间步内的瞬态或任意下游时序。

### HX1K 对照

[原例及手写旁路](stage-36a.md)与[本次重建](../experiments/stage36d/results.json)使用相同镜像、引脚、25 MHz 约束、布线选项和种子 41。FF 与 LUT 为映射数，LC 为实际打包占用。频率仅为 nextpnr 的同域估计。

| 实现 | RAM 块 | FF | LUT4 | LC | 估计 MHz |
|---|---:|---:|---:|---:|---:|
| 默认读旧值，语义不同 | 1 | 73 | 75 | 118 | 240.91 |
| 默认读新值 | 0 | 4112 | 8032 | 需要 12130，可用 1280 | 放置失败 |
| 读旧值加工程显式旁路 | 1 | 105 | 134 | 193 | 226.40 |
| 试验读新值，双 RTL 各自 | 1 | 106 | 132 | 207 | 226.55 |

实验后端比显式旁路多用 14 LC。两种输出各用对应语言模式解析，独立综合、布局布线、打包与解码。本例生成的双 RTL 内容相同，位流也逐字节相同，计为一个设计。逐一核查 4,096 个初值位、时钟、使能和封装引脚。两种输出在 RTL、映射、布线和解码后各核对 5,450 拍、10,899 个 16 位样本，与默认工程的独立预期一致。默认失败项重建到映射仿真与放置失败为止。

## 附加检查

1. [独立数组判据](../experiments/stage36a/bypass/check.py)与[测试台](../experiments/stage36d/known.sv)覆盖宽度与深度 1×1、8×3、16×256、65×5。解释器和两种 RTL 各验 148,004 拍，含全部 65,536 个 16 位掩码、越界地址、关读、连续写与复位。该组在 RTL 层执行，器件层只测上表所列规模。
2. [无镜像的单比特四态对照](../experiments/stage36d/four.sv)在首次读验证 X，随后遍历旧位和七个输入的 0、1、X、Z。每个组合检查写入、读取、待测操作、保持和再读。上升沿高有效复位、下降沿低有效复位、上升沿无复位各 327,681 拍，每种格式合计 983,043 拍。无复位版本忽略复位输入。故意去除读使能后，六次均在第 2 拍出现原值 X、实际 0。
3. 四态试验只比较新旧 RTL。解释器对有效写入的未知控制等仍按原规则诊断。未证明任意电路、未初始化器件状态或其他综合器上的一致性。未测配置不启用默认优化。

## 复跑

沿用 [36a 工具环境](stage-36a.md)，从仓库根分别构建。完整复跑需要一个尚不存在的输出目录。更换编译器时会单列程序摘要差异，其他输入、工具、网表和结果仍须一致。只验证归档位流时可跳过两次构建，指定固定版 Yosys iCE40 模型文件并准备 Icarus、IceStorm。

```sh
python3 -m unittest discover -s experiments/stage36d -t .
python3 -m experiments.stage36d.bitstream "${XUMI_ICE_ROOT:-/usr}/share/yosys/ice40/cells_sim.v"

cargo build --release --locked --bin xumi
cargo build --release --locked --bin xumi --features experimental-ram-forwarding --target-dir target/forward
python3 -m experiments.stage36d --baseline target/release/xumi \
    --candidate target/forward/release/xumi --out target/check36d --compare
```
