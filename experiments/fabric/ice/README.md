# iCE40 纯数据包

本轮按[原生验收](../../through183/README.md#原生位流追加登记)单独核对数据包。基线为 `e3198089`。设备数据在选定电路之前独立准备，不读取工程、约束、布局、网表、参考位流或外部工具输出。

## 预登记判据

以 Ubuntu 26.04 的 `fpga-icestorm-chipdb=0~20250207git7fbf8c0+dfsg1-1build1` 中的 IceStorm 数据为输入。下列期望按芯片几何、封装表和存储阵列计算。配置位数包含四个 CRAM 象限和全部 BRAM 原始位，不含协议字节；每个逻辑位置在 LUT 与正沿触发器两种配置之间互斥。

| 料号与封装 | 逻辑位置 | RAM | 硬乘法器 | 封装 I/O | 配置位 | 独立时钟脚 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| HX1K-TQ144 | 1,280 | 16 | 0 | 96 | 256,768 | 21 |
| HX8K-CT256 | 7,680 | 32 | 0 | 206 | 1,079,808 | J3 |
| UP5K-SG48 | 5,280 | 30 | 8 | 39 | 831,488 | 20、23 |

- 用第 175 阶段三组固定引脚与独立测试台，在种子 1、7、41 上从空目录生成。隔离的 `xumi` 只接收设计、约束和两份器件数据。参考工具只读取已生成的位流并在独立环境解码、检查引脚与硬件行为。HX8K 核对层次与重复输出，HX1K 逐位检查初始化和低有效掩码，UP5K 核对双时钟、读旧与组合乘积，缺时序弧不计达标。
- 拒绝器件号与数据库不一致、资源数量不符、封装不符、相互排斥的选择、未接通的网络。以单一逻辑或 RAM 初始位变化检验旧判据能拒绝，撤销后复原。硬件烧写、启动和电气行为均为 `not_run`。

## 使用数据包

获取 CI 制作的器件数据后，选择一个目录传给 [`xumi implement`](../contract.md)。例如约束的 `part` 为 `hx8k`、`package` 为 `ct256`，`pins` 用 `"clk":"J3"` 和各位的真实封装脚号。时钟只能绑定到本封装上具有专用全局时钟连接的脚位；所有普通输入、输出均使用未注册的单端模式。示例中的 `pins.json` 需覆盖全部顶层端口位，脚位分配见第 175 阶段的 [HX8K 输入](../../../extensions/ice40/boardless/hx8k/pins.pcf)。

```sh
xumi implement examples/mapping/TraceTop.xum --lib examples/mapping/TraceLane.xum \
  --pins pins.json --device-data "$DATA_ROOT/hx8k-ct256" --seed 1 --out trace-1
```

## 仅供制包者

在没有任何设计文件的目录中解出本目录即可制包。只读芯片描述 `chipdb-*.txt` 和开关时延 `timings_*.txt`，不使用 IceStorm 程序；运行 Xumi 时不需要这些输入、制包脚本或 Python。分发生成的数据时随附 [NOTICE](NOTICE)。

```sh
root=$(mktemp -d)
for part in hx1k-tq144 hx8k-ct256 up5k-sg48; do
  python3 -B -m experiments.fabric.ice \
    --chipdb /usr/share/fpga-icestorm/chipdb --part "$part" --out "$root/$part"
done
cp experiments/fabric/ice/NOTICE "$root/NOTICE.ice40"
```

- [布局](layout.py)将物理位映射到连续的 CRAM 和 BRAM 地址。UP5K 的上半区高度和块 RAM 行宽均与下半区不同。设备数据只列出记录头、数据区间和校验规则，设计内容由 Xumi 填入。依据 [IceStorm 格式说明](https://github.com/YosysHQ/icestorm/blob/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/docs/source/format.rst)及[象限坐标表](https://github.com/YosysHQ/icestorm/blob/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/icepack/icepack.cc#L1214-L1336)。
- [开关](database.py)逐条记录同一导线的别名、方向及通断所需的全部位。路由开销采用有数据的开关类型上升、下降最大值向上取整到 ps；无数据记 0。跨距按同类最长线估算，**不能代替单元弧、引脚约束或时序签核**。
- [逻辑](sites.py)按 [LUT 表](https://github.com/YosysHQ/icestorm/blob/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/docs/source/logic_tile.rst)排列真值位。正沿寄存器用一个位置的 LUT 直通输入 0，时钟由同一块内的八个位置共享。未将进位链、PLL、DDR 或寄存 I/O 作为可选模式。
- [硬块](hard.py)提供 256×16 反沿写 RAM（模式 0，逐位低有效写掩码）和 UP5K 无符号 8×8 全积（组合 MAC16 的低半输入、低 16 位输出）。分别按每个站点的别名和配置表映射，不假定所有 RAM 的上下半区或所有 DSP 的配置坐标相同。参见 [RAM](https://github.com/YosysHQ/icestorm/blob/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/docs/source/ram_tile.rst)、[UltraPlus](https://github.com/YosysHQ/icestorm/blob/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/docs/source/ultraplus.rst) 和 [nextpnr 0.9 的默认旁路配置](https://github.com/YosysHQ/nextpnr/blob/9715a1d56580d0652b4a90d58eb4096ba537e3ce/ice40/bitstream.cc#L834-L867)。

[同拍同址冲突](https://yosyshq.readthedocs.io/projects/yosys/en/v0.52/getting_started/example_synth.html#memory-blocks)没有旧值保证。数据修订 `icestorm-20250207-xumi-2` 按实际 WCLK 所在 tile 选择反相写时钟。第一次时钟从低到高并复位，正沿读且采样写事务，负沿写。不可把正沿写时序表直接当成负沿表；[半周期和缺弧](../timing.md)另验。旧修订只用于重放当时的数字反例。
