# 36b · ECP5 上的调色板初值与复位

**两套调色板的 192 个初值位均从实际综合结果中恢复。** SystemVerilog、Verilog 和字级 RTLIL 各使用三个 ECP5 分布式 RAM。直接门级路径把存储展开为 192 个额外触发器。四种输出都通过了上电读表、在线更新、同址读写和复位保持检查。复位前的显示寄存器有明确的模型差异。

[验收约定](../experiments/stage36b/README.md)在 `5d01dd4` 登记。[电路与独立预期](../experiments/stage36b/__init__.py)见 `4b792ad`，[映射与仿真](../experiments/stage36b/__main__.py)见 `1dbe16d`，[原始摘要](../experiments/stage36b/results.json)与[离线回归](../experiments/stage36b/test_palette.py)见 `392f0cf`。

## 硬件与输入

[Pixel](../experiments/stage36b/project/Pixel.xum) 每拍接收一个 4 位色号。`preview` 始终给出当前查表颜色。上升沿采样 `show`，有效时将写入前的颜色锁到 `rgb`，沿后 `valid` 为 1。停送时保持 `rgb` 并清 `valid`。同步高有效复位在上升沿清零这两个寄存器。

[Palette 包](../experiments/stage36b/project/table/Palette.xum)用 `read_now` 读取 16×12 RAM，`channels[2:0]` 依次使能红、绿、蓝三个半字节。对同一个色号更新时，沿后组合预览立即显示新值，显示寄存器仍是写入前的值。复位抑制写使能并保留 RAM 内容。[子包清单](../experiments/stage36b/project/table/xumi.toml)绑定 PALETTE，[顶层锁](../experiments/stage36b/project/xumi.lock)固定其路径及原始摘要。

对地址 i，三个分量分别取 5i+1、3i+4、7i+9 的低四位。第二张表将所有 12 位取反。两表共用输入顺序，各自按十六进制数字替换计算期望。原表先用 24 个事件短测。临时副本换表后，带旧锁构建报 `E_LOCK`，用旧期望更新锁报 `E_MISMATCH`，两次失败均未修改原锁。更新测试、重新锁定后通过。另在副本中切回原表、原锁和原测试，重跑全部事件并核对 SV 逐字节一致。

## 实测

每张表 434 个事件，事件号从 1 开始。每条路径先看全部 16 个上电字，再观测 209 个上升沿及对应的沿前电平。每组输入对照工程解释器、四种输出综合前的仿真，以及四种输出 ECP5 映射后的实际库仿真。RTLIL 仿真用单独进程转成 Verilog，正式映射从原始输出重新开始。

| 事件 | 检查 |
| --- | --- |
| 1～17 | 未产生上升沿，逐地址核对 `preview`，最后断言同步复位并请求写入。Xumi 和综合前 `valid/rgb` 为未知，ECP5 模型为 0。固定检查两种结果 |
| 18～50 | 首次复位沿禁止写入，之后完整扫表无变化 |
| 51～306 | 16 个地址 × 8 种通道使能全部同址写读。原表在事件 84 以 `155` 更新色号 0 的蓝色，预览变为 `145`，显示仍为 `149` |
| 307～370 | 异址更新和交替停送，再对修改后的所有颜色取样 |
| 371～402 | 连续 16 次复位沿，各请求清零一个颜色。预览始终保留更新后的颜色 |
| 403～434 | 解除复位后重读，所有颜色仍与复位前相同且逐字不同于上电表 |

首次复位沿起，剩余 417 个事件在全部正常路径上三路输出逐位一致。[测试台](../experiments/stage36b/bench.sv)分开驱动数据和时钟，显示完整的四态输出。ECP5 的 `TRELLIS_FF` 模型用 `initial Q = srval` 初始化输出寄存器，本例映射参数为 `REGSET=RESET`。这项模型特性不构成 Xumi 对无复位历史寄存器的承诺，使用者应先复位再消费 `valid`。

| 综合输入 | TRELLIS_DPR16X4 | TRELLIS_FF | LUT4 | PFUMX | L6MUX21 |
| --- | ---: | ---: | ---: | ---: | ---: |
| SV、V、字级 RTLIL 分别 | 3 | 13 | 3 | 0 | 0 |
| 直接门级 RTLIL | 0 | 205 | 310 | 84 | 48 |

[结构核查](../experiments/stage36b/audit.py)按实际 `DO` 接线识别颜色分量，核对 `DI`、两路地址、时钟和控制极性。每个 `INITVAL` 的第 4i 至 4i+3 位组成第 i 项的一个半字节。门级输出从 `netmap` 的逐字别名追溯到实际触发器 Q 和 `REGSET`，核对全部 192 个独立存储位。两种表示分别按 LUT4 端口顺序求值，穷举复位、写使能和三个通道选择位，门级使能另穷举所有写地址。

在两张表的 SV 映射副本上各翻转一次绿色 RAM 的 `INITVAL[46]`，即色号 11 的 RGB 第 6 位。静态检查均定位到索引 11，原库回放均在事件 12 首次出错。原表 `856` 变成 `816`，反色表 `7a9` 变成 `7e9`。每张表各 13 个事件受影响，更新绿色后最后一次错误显示出现在事件 139。离线测试从损坏的初始字独立重建错误轨迹并核对全文摘要。

## 复测命令

从仓库根运行。短测需要 Python 3.11+ 和默认 release。全量另需 Yosys 0.52、同版 yosys-abc、Icarus Verilog 12.0 与 vvp。使用 Yosys 安装目录下原始的 `share/yosys/ecp5/cells_sim.v` 及其包含文件。首次运行指定新的工作目录。

```sh
python3 -m xumi_tools project experiments/stage36b/project/xumi.toml --compiler target/release/xumi --events --locked
python3 -m unittest discover -s experiments/stage36b -t .
python3 -m experiments.stage36b --compiler target/release/xumi --out target/palette36 --compare
```

归档使用默认程序摘要前缀 `5315edc0`。不同工作目录复跑，报告逐字节一致。`--compare` 连同工具身份逐项比较。其他构建可去掉该选项后独立核对新旧文件。另用合并期间的默认程序 `0c84a40e` 与实验程序 `66e453e5` 各完整重建，只有 `tools.xum` 摘要不同。这里的 `read_now` 没有使用同步读转发。

本项验证 Yosys ECP5 目标的映射与零延迟数字模型，未做具体封装的布局布线、位流、器件上电过程和时序签核。与 [R8 的打包连接回放](stage-33a.md)分层记录。本例不需要进位模型修正，也未使用 DP16KD。不能将此结果外推到无初始化保证的目标，例如 [SG13 的当前时序适配器](stage-31b.md#验收与边界)。
