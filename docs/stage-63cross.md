# 63　层次乘加的同步复位预算

**推荐用 `reset` 显式声明复位到达窗口。** 本轮比较[外置场景](../experiments/stage63cross/scene.toml)、允许 `input` 约束同步复位的试验版、[显式复位](../experiments/stage63cross/reset.xumt)三种方案。三者给出相同的电路和复位路径检查。把复位端口改作普通数据时，显式声明能在编译时定位失效约束。

## 顶层只有接线

[事前判据](../experiments/stage63cross/README.md) `08998e7f` 固定现有 [Mac2](../examples/mac/Mac2.xum) 的端口、激励与映射要求。顶层无寄存器，通过旧式 `bit` 端口将 `rst` 传给两个 [Mac1](../examples/mac/Mac1.xum)。两处实例共享定义，每处各有 8 位权重、8 位激活和 32 位部分和。复位优先于装载和乘加。时序声明只描述顶层端口一次。

```xumi
timing for Mac2 {
    reset rst relative rising(clk) min 100ps max 200ps
}
```

另用[板级文件](../experiments/stage63cross/board.xumt)声明 20 ns 主钟和普通数据预算。两种候选都报告 96 位同步高有效寄存器、0 个时钟控制的存储对象、时间边界 1/10 和 1/5 ns，L0 保留 `sta: not_run`。

[常驻验证](../experiments/stage63cross/edits.py) `c801aa5d` 对显式复位版逐步比对 14 个 V1 响应与 14 次独立进程。缓存字段单验。改外置上下界时复用三个定义并重查时序，改成内联只重建顶层。同值的内联与外置预算保留两个来源。差 1 ps 时在 `reset.xumt:2:5` 报冲突并关联 `Mac2.xum:8:12`。注入错误后再发上一份成功请求，能复用原定义和预算。未测性能。

- 端口重构时把硬件复位改接 `clear`，旧 `rst` 改成普通数据并参与装载使能。`input rst` 版继续给它分配数据预算，新复位出现在 `unconstrained_io`。逐项要求完整覆盖的后续流程仍能发现缺项。`reset rst` 在 `reset.xumt:2:11` 即报 `E_TIMING_TARGET`。
- 在原设计上写 `input rst`，基线和显式复位版都拒绝。此外试验错沿、移除全部状态消费者，也分别在复位预算文件中定位。上述故障均与独立编译诊断一致。

## 数字与物理结果

[逐项归档](../experiments/stage63cross/results.json) `e3c1b793` 覆盖基线 `774f9e66`、候选 `1831db4e` 和包 `5117da4d`。每组的解释器、Verilog、SystemVerilog、字级及门级 RTLIL 均通过同一份[整数预期](../experiments/mac/oracle.py)。4,096 次上升沿含 17 次复位，首沿前未知状态不计，之后按沿前和沿后核对全部 6 个输出。四种输出逐格式字节相同。注入权重初值为 1 的错误时，首沿后 `weight0` 应为 0，实际为 1。第二级错误直通激活值时，第 2 沿后 `act1` 应为 0，实际为 3。各条路径均检出对应首差。

[单钟实验](../experiments/stage63cross/sta.py) `f82b9771` 复用 SG13G2 包中的映射、端点归属、SDC 和 OpenSTA 复核代码，未改变双主钟任务的适用范围。场景只在实验中显式读取。三种方案均用典型角映射，得到 1,320 个单元，其中 96 个触发器。按源码逐位核对 Q 归属，并沿 D 反向追踪真实连线。2,224 对可达端点中只将 `rst` 启动的 96 对送入本次 STA。各方案每角 192 项，三角共 576 项。SDC、网表、每项检查结果均相同。

| SG13G2 角 | 最差建立裕量，ns | 最差保持裕量，ns |
| --- | ---: | ---: |
| 快 | +19.141138 | +0.163416 |
| 典型 | +18.832331 | +0.192943 |
| 慢 | +18.310143 | +0.234326 |

仅改显式复位窗口，上界改 21 ns 时三角共有 288 个建立违例，下界改 −10 ns 时另有 288 个保持违例。典型角误切一条实际复位路径，OpenSTA 进程成功退出，核验因缺少 `rst → g2448/D` 保持检查而报 `E_COVERAGE`。结论仅适用于理想主钟下这些同步复位路径。未验其余路径、布线寄生、恢复和移除。

## 从仓库根复测

离线检查用 `python3 -m unittest discover -s experiments/stage63cross -t .`。全量重建需要 Bash、Python 3.11+、Git、patch、Rust、Icarus 12.0、Yosys 0.52 与 [OpenSTA 及三角模型](stage-57.md)。下列命令在临时副本中构建，`--compare` 允许三个编译器摘要随构建变化，其余归档一致才通过。

```sh
set -e
work=$(mktemp -d)
for rev in 774f9e66 1831db4e; do
    mkdir "$work/$rev"
    git archive "$rev" Cargo.toml Cargo.lock build.rs src examples | tar -x -C "$work/$rev"
done
build_trial() {
    cargo build --release --locked --manifest-path "$work/$1/Cargo.toml" \
        --target-dir "$work/build" --bin xdl "${@:3}"
    cp "$work/build/release/xdl" "$work/$2"
}
build_trial 774f9e66 scene
build_trial 1831db4e reset --features experimental-reset-budgets
patch -d "$work/1831db4e" -p1 < experiments/stage63/input.patch
build_trial 1831db4e input --features experimental-reset-budgets
python3 -m experiments.stage63cross --old "$work/scene" --input "$work/input" \
    --compiler "$work/reset" --liberty "$XDL_LIBERTY" --out "$work/run" --compare
```
