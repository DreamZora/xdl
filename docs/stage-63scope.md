# 63　同步复位到达时间的适用范围

在 [F40](language-feedback.md#f40-同步复位与接口预算) 的[三方案对照](../experiments/stage63/README.md)中，**专用 `reset` 声明能在重构改变端口用途时保留原来的检查意图**。例如将 [Short](../experiments/stage63scope/Short.xum) 中的高有效复位改为[显式数据选择](../experiments/stage63scope/Data.xum)，保留模块名、全部端口名称和位宽、时钟及原时序文件。Yosys 对两者都推断出同一类 `$sdff`，同步清零脚均接 `rst`。方案 B 的 `input rst` 仍然通过，报告从复位变成了数据预算。方案 C 的 `reset rst` 在新电路上报 `E_TIMING_TARGET`。如果本来就要约束数据输入，仍可以明确写 `input rst`。

## 基线与实际使用者

[事前判据](../experiments/stage63scope/README.md) `3775650b`。[13 组电路](../experiments/stage63scope/cases.py)分别对照 [Rust IR 和 timing](../experiments/stage63scope/test_scope.py) 的真实层次、域和端口，再从 [Verilog 综合出的通用单元](../experiments/stage63scope/test_cells.py) 独立核对每个 Q、时钟、触发沿、复位来源、极性与复位值。这里按每个实例展开逻辑状态，同一份子模块定义会有多个使用者。

| 电路与变体 | 实测使用者 | 方案 C 的判断 |
| --- | --- | --- |
| Short 上升沿、下降沿、双沿 | 简写 `bit` 实为复位输入，控制 1 位 | 前两组分别接受对应沿。双沿均拒绝，常规 Verilog 导出另报 `E_TARGET` |
| Data | `rst` 仅参与数据选择 | 普通数据口，拒绝复位预算 |
| Pair 同步、直接异步、异步断言同步释放 | 顶层无寄存器。两个 Lane 的 `clear_n` 均接低有效 `wipe_n`，各控制 2 位 | 同步模式接受 4 位。两种异步模式均拒绝。同步释放时两个子实例共用父级的一条两级链 |
| Shared 两个时钟、同钟相反沿 | 一个外部输入异步断言，分别同步释放。每个域有 1 位业务状态、2 位释放状态 | 均拒绝。即使时钟端口相同，不同沿仍有独立的释放链 |
| Unused | `spare` 无域，`wipe` 所属域仅做组合转接 | 分别报无同步复位归属和无状态消费者 |
| [LevelBridge](../examples/clocks/level.xum) | 源域 1 位，目的域同步器 2 位及独立的两级释放链 | 接受源域同步复位。目的域外部低有效异步断言仍须检查恢复和移除 |
| [EventMeter](../examples/stage61/EventMeter.xum) | 每域有 3 位计数、1 位握手状态和 2 位电平同步器 | 两根复位分别匹配本域时钟，计 6 位和 6 位。错域、错沿均拒绝 |
| [Ram](../examples/storage/ram.xum) | 逻辑 IR 中无普通寄存器。1 个存储对象含 8 位同步读结果和按位写抑制 | 接受一个时钟控制的存储对象。清零读结果，复位期间禁止 8 个掩码位写入，阵列内容保留 |

基线 `774f9e66` 先给所有普通输入输出加预算，再逐个加入复位输入的 `input` 声明。20 个端口与参考钟组合全报 `E_TIMING_TARGET`，包括没有使用者的端口。另有 8 个非法工程在 IR 和 timing 导出时都报 `E_RESET`。其中 5 组复用同一复位，分别为共享同步复位、共享直接异步复位、共享时混用方式、极性不一致、相同时钟重复相同有效沿。另 2 组父子复位方式或极性不同，1 组将复位作为数据读取。

## 两种候选的差异

[逐例复测](../experiments/stage63scope/__main__.py) `3d2ae5fc` 对 20 个组合各查上升和下降两个参考沿，另加 Data 的两个沿，每个候选共 42 项。对照[归档](../experiments/stage63scope/results.json)中每项的端口、时钟、边沿及负载数。数组依次为受控寄存器位数和带时序访问的存储对象数。

| 候选 | 接受复位 | 接受为普通输入 | 拒绝 |
| --- | ---: | ---: | ---: |
| B 扩展 `input` | 7 | 2 | 33 |
| C 独立 `reset` | 7 | 0 | 35 |

两种候选确认的同步复位使用者合计 19 位寄存器、1 个存储对象。Data 只有上升沿那一项对应原先有效的 Short 时序文件。下降沿在重构前已经与 Short 不匹配，两项不能计作两个独立的重构漏检。

这里检查逻辑适用范围。通用单元可能在工艺映射后合并、分解或被移除。L0 只验预算与归属，保留 `sta: not_run`。没有覆盖布线寄生、异步恢复移除、硬 RAM 模型和真实时序裕量。

## 从仓库根复测

需要 Python 3.10+、Rust、Yosys 0.52、Git 和 patch。先验常规构建。B 试验分支专用于写法对照，常规构建仍须拒绝对复位使用 `input`。

```sh
cargo build --release --locked --bin xumi
XUMI_COMPILER=target/release/xumi python3 -m unittest discover -s experiments/stage63scope -t .
```

两种候选从同一修订重建。将修订导出到独立临时目录，C 先测，随后只在该目录内应用 B 的[最小改动](../experiments/stage63/input.patch)。

```sh
set -e
work=$(mktemp -d)
git archive 1831db4e Cargo.toml Cargo.lock build.rs src examples | tar -x -C "$work"
check_scope() {
    cargo build --release --locked --manifest-path "$work/Cargo.toml" \
        --target-dir "$work/target" --bin xdl --features experimental-reset-budgets
    python3 -m experiments.stage63scope --compiler "$work/target/release/xdl" \
        --keyword "$1" --compare
}
check_scope reset
patch -d "$work" -p1 < experiments/stage63/input.patch
check_scope input
```
