# 第 37 阶段 · 换器件模型后哪些适配可以去掉

**这次没有一项可以去掉。** 固定 Icarus 12.0，把 Yosys 0.52 的器件仿真库换成 0.72 的原始源码。两组都复现了 [ECP5 的进位和布线连接问题](stage-33a.md)及 [iCE40 的引脚初值问题](stage-33b.md)。原样保留第 33 阶段的局部适配。未修改机器已安装的库、工具默认行为、语言或目标包。

[事前约定与补充控制](../experiments/stage37/README.md)始于 `3493168`。[输入清单](../experiments/stage37/models.json)固定上游两个标签所指向的提交与每份文件的 SHA-256。0.52 用[旧版 ECP5](https://github.com/YosysHQ/yosys/tree/fee39a3284c90249e1d9684cf6944ffbbcbb8f90/techlibs/ecp5)和[旧版 iCE40](https://github.com/YosysHQ/yosys/blob/fee39a3284c90249e1d9684cf6944ffbbcbb8f90/techlibs/ice40/cells_sim.v)，共五份模型文件，均与本地安装版逐字节相同。0.72 用[重组后的 Lattice 模型](https://github.com/YosysHQ/yosys/tree/fef57373cb4dd79fa27f5f4d1e8e0fcbf8502026/techlibs/lattice)和[iCE40 模型](https://github.com/YosysHQ/yosys/blob/fef57373cb4dd79fa27f5f4d1e8e0fcbf8502026/techlibs/ice40/cells_sim.v)，共七份文件。显式获取时分别带上 [0.52 许可](https://github.com/YosysHQ/yosys/blob/fee39a3284c90249e1d9684cf6944ffbbcbb8f90/COPYING)与 [0.72 许可](https://github.com/YosysHQ/yosys/blob/fef57373cb4dd79fa27f5f4d1e8e0fcbf8502026/COPYING)，两版均为 ISC。仓库只保存摘要、探针和实测结果。

## ECP5 的四项判定

| 项目 | 两版原库在 Icarus 中的行为 | 保留的措施 |
| --- | --- | --- |
| [TRELLIS_COMB 的 CCU2 模式](../experiments/stage33a/carry.sv) | 8 种 A、B、进位输入中，和位都正确，进位输出全为 Z。首项应为 `00`，实为 `z0` | 模型副本只将唯一的局部 `wire FCO` 声明换成对输出的连续赋值。8 项全通过。故意将输入进位接地，4 项失败，输入 100 时应为 01，实为 00 |
| [DCCA](../experiments/stage37/packed.sv) | 仅加载仿真库时无法解析。补入黑盒声明后可编译，但 0101 输入得到 zzzz | 只在未连接 CE 的配置核对直连。两级缓冲的 4 个输出采样正确，增加 CE 即拒绝 |
| TRELLIS_RAMW | 仿真库和补入黑盒声明后的库都无法解析该模块 | 独立枚举八个输入脚的 256 种组合，适配输出的八位排列逐项吻合。额外接上 WDO4 时拒绝 |
| 布线参数 | TRELLIS_FF 的 SD、TRELLIS_COMB 的 WCKMUX、TRELLIS_IO 的 DATAMUX_MDDR 和 DATAMUX_ODDR 均报参数不存在 | 继续按第 33 阶段的已知模式显式检查，未知模式停在覆盖边界 |

[检查程序](../experiments/stage37/checks.py)给旧版[布线连接适配器](../experiments/stage33a/physical.py)构造最小输入。引脚预期按来源到目标排列，A0 至 D0 分别去地址位 3、1、2、0，A1 至 D1 分别去数据位 1、3、0、2。第 33 阶段以实际映射别名核对过 514 组连接。本次穷举只检查 RAMW 接线，不重复宣称 RAM 初始化和读写时序通过。进位问题发生在打包后的 TRELLIS_COMB 分支，原工程综合映射用的 CCU2C 另有独立实现。

## iCE40 初值控制

只看双向脚时，单改输出过程就可消除首差。因此追加[三种模式并列的控制实验](../experiments/stage37/io.sv)。使用先前 HX1K 布线中的组合输入、组合输出和双向模式，PIN_TYPE 分别为 `000001`、`011001`、`101001`。数据在声明处初始化为 0，先不翻转，等待一个仿真时间单位后首次采样，再切换数据和外部驱动。

| 只在 SB_IO 副本中改变初次求值 | 输入脚和采样值 | 输出脚 | 双向脚和回读值 |
| --- | --- | --- | --- |
| 原库 | 0X | X | XX |
| 只改输入过程 | 00 | X | XX |
| 只改输出过程 | 0X | 0 | 00 |
| 两处都改 | 00 | 0 | 00 |

原库的组合过程等待输入变化。初值在监听前已经稳定，导致首项未知。测试不补额外翻转。仅将对应的 `always @*` 换为 `always_comb`，使其在仿真开始时也求值。改动范围由[既有适配](../experiments/stage33b/audit.py)限定，未触碰 DDR 延时过程。每种情况检查九组五位观测。首次翻转后的八组均一致，包括释放时 ZZ、驱动冲突时 XX 和撤销后的恢复。首项的 X 与预期争用的 X 分别判定。

## 重放与证据边界

从仓库根运行，离线回归只需 Python 3.11+。六项检查覆盖来源变更、进位、三种 I/O 模式、缺定义与悬空、接线排列和缺样反例。[归档](../experiments/stage37/results.json)保存两份模拟器程序的版本与摘要、实际输入和改动副本摘要、全部数字观测及首差。没有将原库失败记为成功。

```sh
python3 -m unittest discover -s experiments/stage37 -t .
```

首次获取需网络，使用空目录。已有精确匹配的 Yosys 0.52 安装目录时，可直接把 `--baseline` 指向其 `share/yosys` 并略过该版下载。[获取入口](../experiments/stage37/fetch.py)先核对所有文件，再写入指定目录。[仿真入口](../experiments/stage37/__main__.py)只读本地文件，需要 PATH 中有 iverilog 和 vvp，无需安装 Yosys 0.72。

```sh
set -eu
mkdir -p target
work=$(mktemp -d target/models37.XXXXXXXX)
python3 -m experiments.stage37.fetch v0.52 "$work/base"
python3 -m experiments.stage37.fetch v0.72 "$work/new"
python3 -m experiments.stage37 --baseline "$work/base/techlibs" \
    --candidate "$work/new/techlibs" --compare > "$work/results.json"
cmp experiments/stage37/results.json "$work/results.json"
```

安装版和两次独立取材的原库得到完全相同的报告。不同构建的 Icarus 可能改变二进制摘要，去掉 `--compare` 后可以分项核对结果。未识别的库文件、预期外的编译错误和引脚偏差都会中止。换新修订时先核验许可与摘要，若原始探针已通过，再用原工程重新映射、布线、核验时钟约束和逐拍引脚。此次没有用 0.72 综合工程，没有验证 DDR、门控时钟、器件全部模式、实际时延、电气或上板条件。
