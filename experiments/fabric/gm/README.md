# CCGM1A1 / FBGA324 器件数据

这里是制包方的离线转换器，输入是 [Project Peppercorn 1.15](https://github.com/YosysHQ/prjpeppercorn/tree/c9fbd13c7d671a41285d2cc176842a601611ea3e) 的器件数据。工程侧只需成品数据目录与单个 `xumi`。包内不能含电路、约束、映射答案、预先布好的路径、镜像、可执行程序或脚本。

## 预登记

沿用[原生生产要求](../../through183/README.md#原生位流追加登记)和[第 181 阶段引脚及逐沿预期](../../stage181/README.md)，起点 `e3198089`。第三方工具只作独立验收；不要求原生布局与外部布局相同。

- 在无工程输入的目录制包。只读 `gatemate/` 的数据库与 `delay/` 的 `worst_spd` 数据，版本不合或缺项须拒绝。只产生 `device.json` 和 `switches.bin`。另附上游来源与 [ISC 许可](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/COPYING)。
- 依据 160 × 128 个 CPE 位置、162 个单端 GPIO、4 个可选时钟源、4 × 8 个 RAM 块核对站点。普通逻辑和寄存器互斥，输出引脚与 RAM 对实际使用的桥接单元排他。换错封装、时钟放普通引脚、同一资源重复占用必须拒绝。
- 对被选路径逐段核验 IM、OM、大/小交换盒及长线驱动的配置和极性。未使用的选择器有默认输入，不得由此把未布线端点算成已连通。无时序数据的段不作为达标依据。
- 由独立使用方从镜像解码，验证计数器的使能、回绕、复位和掩码 RAM 的全部 2,048 字。修改真值、交换引脚、翻转初始化位必须在对应行为处检出。零初始化也要写出完整 SRAM 数据。无实板，烧写、上电与电气验证均为 `not_run`。

## 制包和使用

由 CI 在工程之外准备已审阅的上游修订 `c9fbd13c7d671a41285d2cc176842a601611ea3e`，保留其 `gatemate/`、`delay/` 和 `COPYING`。制包主机只需 Python 3.10+ 标准库，`--database` 指向这份受信任的检出，`--out` 必须是新目录。转换器会导入该修订的数据库模块，因此不能将不受信的目录当作上游检出。

```sh
python3 -B -S -m experiments.fabric.gm --database "$PEPPER" --out "$DATA_ROOT/ccgm1a1-fbga324"
cp "$PEPPER/COPYING" "$DATA_ROOT/PEPPERCORN-LICENSE"
```

工程使用方提供自己的电路和引脚表。例如以下 JSON 与 [pulse_count.ccf](../../stage181/pulse_count.ccf) 使用相同位置，另存为 `pins.json`：

```json
{"part":"ccgm1a1","package":"fbga324","pins":{
  "clk":"IO_SB_A8", "rst":"IO_EB_B0", "en":"IO_NB_A0",
  "q[0]":"IO_EB_B1", "q[1]":"IO_EB_B2", "q[2]":"IO_EB_B3", "q[3]":"IO_EB_B4"
}}
```

```sh
xumi implement experiments/stage181/pulse_count.xum \
  --device-data "$DATA_ROOT/ccgm1a1-fbga324" --pins pins.json --seed 1 --out new-run
```

## 设备数据的范围

- **站点与资源。** 采用 Peppercorn 原始坐标。每颗 CPE 用一棵两输入 LUT 或独立上升沿触发器，两种模式均占两个半块；触发器不承诺上电值。GPIO 只用单端无寄存模式。全局时钟 GLB0 可以从 `IO_SB_A5` 到 `IO_SB_A8` 选择一个。每个独立 RAM 块使用 0 号半块、单 A 口非 ECC、2,048 × 10 位、逐位写掩码、写时保持。逻辑地址低位对应 ADDRA0[4]、[5]，高位对应 [7:15]；初始化按每 80 位前 40 位映射。
- **连通性。** [公开连接表](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/die.py)中的大、小交换盒、长线、IM、OM、IOES 和全局时钟覆盖完整单芯片网格。折叠固定导体，保留反相扇出和选择器。未启用专用进位、PLL、收发器和多 die 互连。路由权重取 [1.15 的命名时延类](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/chip.py)中 `worst_spd` 的上升/下降较大值，未建模取 0；通用时延类不能代替逐位置和逐端口 STA。
- **配置空间。** [位地址](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/libgm/src/TileBitDatabase.cpp)顺序为 82 × 66 块 112 字节 tile、4 × 8 块 27 字节 RAM 配置、4 × 8 块 5,120 字节 RAM 内容、12 字节时钟选择和 10 字节状态。每区按行优先，字节内低位在前。长线驱动器的异地使能位按[开关盒位置](https://github.com/YosysHQ/nextpnr/blob/4f840b1d7d5fddc0f15aebb8126e65423e70dfd6/himbaechel/uarch/gatemate/bitstream.cc#L182-L223)换算。
- **帧顺序。** 按[单芯片配置流](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/libgm/src/Bitstream.cpp)先写时钟，再写 RAM 配置和内容，后写互连、GPIO 和 CPE，最后更改状态。记录中只包含格式、数据区偏移和条件；实际负载、长度及两段 CRC 由原生编码器生成。
