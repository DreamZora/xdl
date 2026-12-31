# 98　一个状态在两个沿上更新

[双沿样例](../examples/clocks/both.xum)用 `sync both(clk)` 让同一位在上升沿和下降沿都能改写。低有效复位优先于使能，只在沿上生效。**普通工程用显式事件仿真。** 若要接外部仿真器，双 RTL 加 `--sim-rtl`。需要映射时，本次在 HX1K 上跑通了一个[显式试用包](../experiments/stage98/clocks/dual/ice40/package.toml)，限下述单比特电路的复位后二态行为。

## 原生边界与实际代价

- 默认 Verilog、SystemVerilog、字级和门级 RTLIL 都在第 4 行第 10 列的 `both` 处报 `E_TARGET`。带 `--extension extensions/ice40/register --device ice40` 的两种 RTL 与绑定报告首次缺该位置，修订 `1dc6f837` 后三项均已定位。把包中的 `edge = "rising"` 直接改成 `"both"` 在制锁时得到 `E_BIND`。现行[寄存器绑定](../src/extensions/schema.rs)只接受单一边沿。
- [目标任务](../experiments/stage98/clocks/dual/ice40/map.py)从编译器读取 IR，要求固定的五个板级端口、一位同步低复位清零、使能写入且输出直连。改边沿、改极性、交换使能分支、改复位值、旁路寄存器均在发出电路前拒绝，定位到各自的表达式。[映射](../experiments/stage98/clocks/dual/ice40/dual_sample.v)使用 `q = up ^ down`。需要写入值 v 时，上升沿只写 `up = v ^ down`，下降沿只写 `down = v ^ up`。复位令 v 为零并打开使能。另一位保持，所以本沿更新后 q 恰为 v。关闭使能且无复位时两位都保持。
- 一个逻辑状态位需要 2 个物理状态位，综合为 SB_DFFE、SB_DFFNE 各 1 个及 4 个 LUT4。布线后 6 个 LC、5 个 I/O、1 个全局缓冲。无额外流水级，每半周期最多接受一位。有反向沿组合反馈，两方向都只有半周期预算。HX1K-TQ144、种子 41、25 MHz 时，nextpnr 报告最慢内部路径从下降沿到上升沿，0.540 + 0.588 + 0.335 = 1.463 ns。按等占空比，半周期预算 20 ns，余 18.537 ns。报告中两方向都可追踪。该数字不含外部 I/O 时序、保持签核及异或输出的瞬态风险，不能当作板级最高频率或无毛刺保证。

## 哪些性质已验证

[验证程序](../experiments/stage98/clocks/dual/__main__.py)按[预登记合同](../experiments/stage98/clocks/dual/README.md)分别从时钟低、高启动，每组 131 个事件，穷举旧值、前后时钟电平、复位、使能和数据共 64 种组合。先关使能设定初始时钟，避免 Verilog 把从 X 变为确定电平当成带数据的有效沿。逐项结果见[归档](measurements/stage-98/clocks/dual/results.json)。

| 观测路径 | 每路两组总数与结果 |
| --- | --- |
| Xumi 解释、两种行为 RTL | 各 262 项一致，含首次复位沿前 4 个未知值 |
| 目标包、综合、布线、位流回读 | 从每组第 3 事件首次复位沿起，各 258 项一致。前两事件物理模型均为 0，和逻辑 X 分列 |
| 两个独立寄存器按当前时钟电平选输出 | 共 24 个差异。各组第 63 事件，关闭使能时应保持 1，切到另一相却变成 0 |
| 去掉复位对使能的覆盖 | 共 16 个差异。各组第 70 事件，复位应写入 0，实际仍为 1 |

前三种器件视图直接使用 Yosys 0.52 未修改的 iCE40 数字模型，Icarus 12.0 按 Verilog-2005 回放。位流经 icepack、iceunpack 和 icebox_vlog 严格单驱动检查，回读出一个上升沿及一个下降沿触发器。模型的两个物理位都有二态初值。若其中一位为 X，另一位异或它后仍是 X，不能假定未初始化的其他工艺也能靠一个复位沿恢复。

[形式判据](../experiments/stage98/clocks/dual/proof.v)只观察外部 q。Yosys `clk2fflogic` 用前一全局步的数据与控制，在本步检测时钟变化，初始一步只建立历史。综合网表和回读网表都以 `-seq 2 -tempinduct` 在归纳长度 1 证明任意二态输入下每步符合更新、保持和复位规则。另对错误使能做四步有界搜索，要求首沿复位，找到下降沿写 1 后下一上升沿禁能复位却未清零。[Xumi 重放](../experiments/stage98/clocks/dual/reset.jsonl)在沿所在行给出其采样输入，另插入停钟断言，第 5 行应为 0，错误实现为 1。证明覆盖数字状态转移，未证明 X 传播、物理建立保持或瞬态。

## 复测与调用

普通仿真只需编译好的单个 `xumi`。下列命令从仓库根执行。

```sh
x=target/release/xumi
d=experiments/stage98/clocks/dual
"$x" examples/clocks/both.xum --events "$d/reset.jsonl" --known-bits
"$x" examples/clocks/both.xum --emit sv --sim-rtl
```

试用包需显式运行受信任的 Python 目标任务。输出顶层为 `dual_sample`，板级引脚见[固定分配](../experiments/stage98/clocks/dual/ice40/pins.pcf)。完整复测使用 Python 3.11+、[HX1K 工具及原始模型](../experiments/stage11/flow.py)、nextpnr-ice40 0.9-3、IceStorm 和 Icarus。重定位的 Debian 工具需按本机安装设置 `XUMI_ICE_ROOT` 和 bubblewrap。复测先用 Rust 生成包锁，再以同一把锁调用目标任务。

```sh
python3 -m xumi_tools extensions --extension "$d/ice40" \
  --run trial.hx1k_dual:map -- "$x" examples/clocks/both.xum
python3 -m experiments.stage98.clocks.dual --compiler "$x" --compare
```
