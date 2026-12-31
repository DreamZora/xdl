# 66　HX1K 块 RAM 的逐脚时序模型

[64e](stage-64ram.md) 的历史存储使用一个 256×16 块。三个布线种子都覆盖了预期的输入检查和读出弧。**SDF 为所有输入写入相同的 100 ps 建立时间和 0 ps 保持时间。** 使用这些默认值会漏掉器件库中的差异。以写掩码为例，库中建立时间的最大值为 273.525 ps，比 SDF 多 173.525 ps。

[判据](../experiments/stage66arcs/README.md)在实现前固定。[核对代码](../extensions/ice40/ram/arcs.py)留在显式传入的 iCE40 扩展包。普通编译和解释不读取这些数据。

## 哪些检查有模型

[布线](../experiments/stage66route/README.md)使用 HX1K-TQ144 和 nextpnr-ice40 0.9-3。种子 41、42、43 各有一个 `history.0.0_RAM`，读写模式均为 `00`，两根钟都取接收域全局缓冲器的上升沿。高三位读地址和写地址共 6 脚空置。下表数值来自 [IceStorm 固定修订的 SB_RAM40_4K 表](https://github.com/YosysHQ/icestorm/blob/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/icefuzz/timings_hx1k.txt#L168-L416)。保留库中三个数值的顺序，单位为 ps。各组内的每一位以及两个数据沿均逐项比对后才合并。

| 引脚 | 连接数 | 采样钟 | 建立 min / typ / max | 保持 min / typ / max |
| --- | ---: | --- | --- | --- |
| RADDR | 8 | RCLK | 163.48 / 180.775 / 203.39 | 45.0979 / 49.869 / 56.1077 |
| RCLKE | 1 | RCLK | 214.215 / 236.878 / 266.511 | 42.2793 / 46.7522 / 52.6009 |
| RE | 1 | RCLK | 78.9214 / 87.2708 / 98.1884 | 67.6469 / 74.8036 / 84.1615 |
| WADDR | 8 | WCLK | 180.392 / 199.476 / 224.431 | 28.1862 / 31.1682 / 35.0673 |
| WCLKE | 1 | WCLK | 214.215 / 236.878 / 266.511 | 21.9852 / 24.3112 / 27.3525 |
| WE | 1 | WCLK | 107.108 / 118.439 / 133.256 | 39.4607 / 43.6354 / 49.0942 |
| WDATA | 16 | WCLK | 129.657 / 143.374 / 161.31 | 28.1862 / 31.1682 / 35.0673 |
| MASK | 16 | WCLK | 219.852 / 243.112 / 273.525 | 0 / 0 / 0 |

- 原库包含 58 个输入脚、两个数据沿和建立与保持两类检查，共 232 行。对实际连接的 52 脚，SDF 每个沿合并建立和保持，共 104 条 `SETUPHOLD`。RE、WE 固定为 1，单独核对。16 个 MASK 脚由写时钟使能经逻辑反相驱动。计入掩码后共有 50 个动态脚，多个脚可共用同一驱动。
- [nextpnr 的 RAM 时序实现](https://github.com/YosysHQ/nextpnr/blob/9715a1d56580d0652b4a90d58eb4096ba537e3ce/ice40/arch.cc#L1138-L1152)按端口与参数决定读写钟和时钟沿。输入的建立与保持只使用统一常数。故每个输入都要核对相应的原库条目。只有掩码的保持时间在库中也全为零，无法据此确定实际器件的最小保持要求。
- 另有 16 条从 RCLK 到 RDATA 的 `IOPATH`。每一位两种输出转换的库值均为 1725 / 1907.49 / 2146.12 ps。nextpnr [提取两种转换的较大最大值](https://github.com/YosysHQ/nextpnr/blob/9715a1d56580d0652b4a90d58eb4096ba537e3ce/ice40/chipdb.py#L231-L248)，并[写入整数延迟](https://github.com/YosysHQ/nextpnr/blob/9715a1d56580d0652b4a90d58eb4096ba537e3ce/ice40/chipdb.py#L1457-L1465)。实测 SDF 每一项均为 2146 ps，路径核对可另用原始小数值。不能用重复的 2146 ps 推断最短延迟。

时序库 SHA-256 为 `a336e731d8f02d4d34f124b0522c026868e8540038984980a1517f1505ef5a01`，本机文件与上游固定修订逐字节一致。库未按读写模式细分。此次只接受两端上升沿、同一全局钟、上述固定模式和引脚集合。其他模式、跨时钟工作、接口时序、最小路径、时钟偏差与器件签核均在本核验范围外。

## 反例与复测

[实测归档](../experiments/stage66arcs/results.json)按种子保留 SDF 和网表摘要。网表仅统一 Yosys 安装路径前缀，以便与[实际布线归档](../experiments/stage66route/results.json)交叉检查。对每份 SDF 分别删除 104 条输入和 16 条读出弧中的任意一条，再分别注入 22 个故障，涵盖同数量重复位、错误采样沿、时钟来源、读出变化、库文件、端口方向和模式等。三个种子共 426 次，均拒绝且命中预期原因。单元检查和[路径计算](../experiments/stage66paths/README.md)分开。

从仓库根运行下列命令。离线测试使用归档。完整复测需 66a 所用的工具环境，`XUMI_ICE_ROOT` 指向该环境的安装根。已有相同交付时可直接指定其目录给 `--routes`。

```sh
python3 -m unittest discover -s experiments/stage66arcs -t .
work="$(mktemp -d)"
python3 -m experiments.stage66route --compiler target/release/xumi --out "$work" --compare
python3 -m experiments.stage66arcs --routes "$work" \
  --library "$XUMI_ICE_ROOT/share/fpga-icestorm/chipdb/timings_hx1k.txt" --compare
```
