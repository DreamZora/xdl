# 53d　用原版 nextpnr 实现 UP5K 一拍乘法并复查 DSP 时序

**优先选择 `cluster`。** [原始 Product](../experiments/stage51timing/Product.xum) 的上升沿 n 采样两个 8 位输入，n+1 沿后交付完整 16 位乘积。每拍可接受下一对，同步高复位清空全部 32 个寄存器并取消在途结果。保留同一份 16×16 组合模式的 SB_MAC16 和外部寄存器，只加位置约束。无符号和补码的内部建立裕量均为 **+3.873 ns**。允许改变 DSP 模式时，`dual` 用双 8×8 的低半部，均为 **+5.723 ns**。

## 从 Xumi 重建

使用[固定的 iCE40 环境](stage-51timing.md)、Python 3.11+ 和默认 Rust release 程序。无需安装 nextpnr 补丁。对可信工具与输入执行以下命令。

```sh
cargo build --release --locked --bin xumi
work=$(mktemp -d)
src=experiments/stage51timing/Product.xum
target=experiments/stage52mapping/up5k.toml
python3 -m xumi_tools mapping "$src" --target "$target" --require product --out "$work/map"
python3 -m xumi_tools mapping "$src" --target "$target" --require product --out "$work/map" --check
cfg=experiments/stage53dsp/product.toml
python3 -m xumi_tools iceproduct "$work/map/mapped.json" --target "$cfg" --layout cluster --out "$work/near"
python3 -m xumi_tools iceproduct "$work/map/mapped.json" --target "$cfg" --layout cluster --out "$work/near" --check
```

先用 [mapping](stage-52mapping.md) 核对源文件、目标与实际硬块，再用 [iceproduct](../xumi_tools/iceproduct/__main__.py) 处理 Yosys 映射后的 JSON。后者只认[目标清单](../experiments/stage53dsp/product.toml)规定的端口与[实际寄存、位序、扩展、模式和布线](../xumi_tools/iceproduct/__init__.py)。它不能凭独立的 JSON 证明对应哪份源码。补码版本将源中唯一的 `umul` 改为 `smul` 并从头重建。在独立新目录使用 `--layout auto` 复现无约束结果，或 `--layout dual` 使用另一种原语配置。

`setup.json` 记录实际原语、各结果位最慢路径、总裕量和产物摘要。`paths.json` 逐项保留引脚与分段延迟。原工具的 `report.json` 保持 `fmax = {}`。退出 0 表示内部建立时间满足目标，1 表示有违例，2 表示输入、工具、覆盖或重建检查失败。带 `--check` 在新临时目录重建，逐字节比较网表、布线、ASC、原始报告、SDF 和两份计算结果。失败目录可能留有诊断产物，应检查退出码。引脚自动分配，`test.asc` 仅用于数字验证。

## 同一周期下的实测

UP5K-SG48，20,000 ps。先试验后[固定验收条件](../experiments/stage53dsp/README.md)，种子 41、1、7、19、83。表中延迟为内部路径所需周期，单位 ps。没有增拍、移动寄存器、调低时钟或切除路径。

| 输入 | 模式 | 种子 41 | 五次范围 | 种子 41 裕量 | 达标 |
| --- | --- | ---: | ---: | ---: | ---: |
| 无符号 | 原始 auto | 22,088 | 20,178～24,024 | −2,088 | 0/5 |
| 补码 | 原始 auto | 21,539 | 20,518～21,539 | −1,539 | 0/5 |
| 无符号 | cluster | 16,127 | 16,127 | +3,873 | 5/5 |
| 补码 | cluster | 16,127 | 16,127 | +3,873 | 5/5 |
| 无符号 | dual | 14,277 | 14,277 | +5,723 | 5/5 |
| 补码 | dual | 14,277 | 14,277 | +5,723 | 5/5 |

种子 41 的两个原始 ASC 与 [51 归档](../experiments/stage51timing/results.json)字节摘要一致。`cluster` 把 MAC 固定在 X0/Y5，寄存器交错分布于相邻两列的四行，每处取 0、2、4、6 四个 LC。去掉 BEL 后与同一输入网表结构逐项相等。`dual` 还调整乘法模式和上下输出选择，将闲置上半输入接零。每组五份 ASC 均不同，约束组复用了同一个内部布局。这里不能推算自由放置成功率或复杂工程的最高频率。

## 逐路径重算

[原版 nextpnr 的端口分类](https://github.com/YosysHQ/nextpnr/blob/9715a1d56580d0652b4a90d58eb4096ba537e3ce/ice40/arch.cc#L1022-L1031)漏掉了组合贯通路径。[独立计算](../xumi_tools/iceproduct/timing.py)读取真实布线网表、原版 SDF 和[同一模式的 IceStorm 数据](https://github.com/YosysHQ/icestorm/blob/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/icefuzz/timings_up5k.txt#L11594)。逐位核对 16 个发起和 16 个捕获寄存器、时钟、扩展、结果脚、模式及目标位置。所有寄存器的全局时钟插入延迟均为 927 ps，发起与捕获端相消。遇到非均匀延迟会拒绝。

用无符号 `cluster` 第 15 位为例，逐段相加为 1,390 ps 时钟到输出、2,847 ps 入线、7,703.28 ps DSP 内部 B[1] 到 O[15]、2,952 ps 出线和 1,234 ps 建立时间。慢角取上升、下降较大值，每条 DSP 弧向上取整，总计 16,127 ps。该口径比 nextpnr 的整数截断保守 0～1 ps。补码 16×16 高位重复接到符号位，计入全部 280 条有效路径，其余三种各 204 条。也保留库中 B 奇数位到前一输出位的物理弧。

[双路对照](../experiments/stage53dsp/__main__.py)把每份真实布线交给[隔离版 nextpnr](stage-53db.md)，要求 ASC 完全相同、SDF 互连延迟相同。30 份布线共计算 6,880 条路径，480 个捕获端点的最慢值按相同舍入规则逐个吻合。首次比较脚本 `fb610b3` 将[详细网络的到达时间](https://github.com/YosysHQ/nextpnr/blob/9715a1d56580d0652b4a90d58eb4096ba537e3ce/common/kernel/timing.cc#L791-L819)当成周期，漏了 1,234 ps 建立时间。`552ea74` 改为加捕获建立时间并扣除公共时钟延迟，两套工具的原始数据不变。

[Lattice UltraPlus 数据手册第 4.20 节表 4.17](https://www.latticesemi.com/api/document/download?id=51968#page=35)给出有符号 8×8 和 16×16 旁路流水寄存器的最高频率 50 MHz。`c517756` 对本工具的这两种有符号旁路配置执行保守上限。两种布局实测请求 16 ns 均在启动布线前被拒绝，单测另查 19,999 ps 与 20,000 ps 的分界。无符号的结果仅依据模型。不能把内部建立裕量折算成厂商保证的更高频率，也不能拿 20 ns 填入内部弧。未覆盖保持时间、外部 I/O 预算、所有工作角或实板。

## 行为与故障

- 四份不同配置的映射网表各用 Icarus 核对全部 65,536 对输入、持续采样、沿前与沿后、复位间隙和在途清除。20 项故障中 18 项有可见首差。另两项只改变 16×16 模式 A 的有符号标志，结果差是 2¹⁶ 的倍数，输出只读低 16 位。两项均须由参数检查检出。
- [实图回放](../experiments/stage53dsp/routed.py)核对种子 41 的六份网表后，仅将分散的 DSP 连接重组为模型总线。保留实际的 33 或 34 个逻辑单元、34 个 I/O 和 2 个全局缓冲器。每份用原始库和 `-g2005` 检查 65,543 沿、196,630 次观察，全部匹配。`-g2012` 每份无符号有 812 处字差，补码有 1,172 处，均来自[引脚首个高电平之前的 X](stage-53io.md)。交换补码 `dual` 的 A[1:0] 后第 3 沿结果从 0072 变成 004c，97,925 处字差与独立整数模型完全一致。功能仿真未回标延迟。
- [14 项篡改](../experiments/stage53dsp/faults.json)覆盖错误符号扩展、DSP 模式、位序、逻辑位置、时钟、时钟偏斜、数据库、延迟单位、漏线、重复网和缺建立时间等，均被拒绝。另将关键路径增加 4,000 ps 后，裕量从 +3,873 变为 −127 ps，正确判为违例。

## 从仓库根复测

离线可查[原版结果](../experiments/stage53dsp/results.json)、[隔离版端点](../experiments/stage53dsp/cross.json)与[实图重放记录](../experiments/stage53dsp/routed.json)。完整比较按[独立构建](../experiments/stage53db/README.md#复测)先准备 `patched`。仅运行原版时可去掉 `--patched "$patched"`，不计隔离版交叉检查。

```sh
python3 -m unittest discover -s experiments/stage53dsp -t .
work=$(mktemp -d)
patched=.tools/nextpnr-up5k-0.9/bin/nextpnr-ice40
model="${XUMI_ICE_ROOT:-/usr}/share/yosys/ice40/cells_sim.v"
python3 -m experiments.stage53dsp --compiler target/release/xumi --patched "$patched" \
  --jobs 6 --out "$work/dsp" --compare
python3 -m experiments.stage53dsp.faults --build "$work/dsp" > "$work/faults.json"
cmp "$work/faults.json" experiments/stage53dsp/faults.json
python3 -m experiments.stage53dsp.routed --build "$work/dsp" --model "$model" \
  --out "$work/pins" --compare
```
