# 135　从扩展包运行原生器件任务

用 `xumi extensions --extension DIR --run 包名:任务` 执行。下列七个 `*_native` 目录可分别复制。包只登记操作、模型、配置、输入和判据；EDA 程序由调用者显式传入。先审阅任务和工具再给 `--trust`，它们以用户权限运行。示例用 Bash，在仓库根运行。

| 包 | 入口和产物 |
| --- | --- |
| [ice40.io](../extensions/ice40/io_native/package.toml) | `replay`（别名 `iceio`）跑 Verilog-2005，`replay_sv` 跑 SystemVerilog-2012。看 `probe.log` 与 `run.log` |
| [ice40.product](../experiments/stage135packages/product/README.md) | `map` 映射同符号全积，`external` 保留外置流水，`place`（别名 `iceproduct`）检查布线和路径，`build` 验收成品 nextpnr |
| [ice40.ram](../experiments/stage135packages/ram/README.md) | `map`、`inspect`、`timing` 核对硬块、初始化、位流和弧。另用 `ice40.io` 回放实际写沿 |
| ihp.sg13g2 [1.2.0](../extensions/ihp/sg13g2_native/package.toml)、[1.3.0](../extensions/ihp/sg13g2_v13_native/package.toml)、[1.3.1](../extensions/ihp/sg13g2_v131_native/package.toml) | 三版分别有 `timing`、`clockpaths`、`dual`，看 `sta/report.json` 和各角的 SDC、日志 |
| [lab.pll](../extensions/lab/pll_native/package.toml) | `verify` 对照模型仿真、派生钟和实际接线，见 `results.json` 与 `clock/` |

[迁移表](python-independence.md)中按包版本统计的 18 个入口均有原生调用。区分两种仿真方言后共 19 个任务。别名用于 `--run`，不沿用 Python 位置参数。旧目录仍用于历史重放。即使包名和版本相同，schema 1 和 2 也须分别制锁；同名包不能同时加载。新任务成功后在指定的新目录写 `task.json`，保留包锁、输入、参数、实际程序及逐步产物。失败后修正输入可重用同一输出位置。

## 保留冷启动差异

安装 Icarus 12.0 与 Yosys 0.52。令 `XUMI_ICE_ROOT` 指向含 `share/yosys` 的前缀。使用未经修改的模型；任务会先核对模型摘要，再按同一语言模式运行引脚探针和用户测试台。

```bash
x=target/release/xumi
w=$(mktemp -d)
p=experiments/stage135packages/io
io=("$x" extensions --extension extensions/ice40/io_native)
"${io[@]}" --write-lock "$w/io.lock"
io+=(--locked "$w/io.lock" --trust
     --tool "iverilog=$(command -v iverilog)" --tool "vvp=$(command -v vvp)"
     --input "model=$XUMI_ICE_ROOT/share/yosys/ice40/cells_sim.v"
     --input "netlist=$p/register.v" --input "bench=$p/tb.v" --data "$p/stimulus.txt")
"${io[@]}" --run iceio --input "expected=$p/expected-v.txt" --out "$w/v"
"${io[@]}" --run ice40.io:replay_sv --input "expected=$p/expected-sv.txt" --out "$w/sv"
```

测试台顶层默认 `tb`；用 `--param top=bench` 选择实际顶层，不影响包内探针。可重复用 `--data FILE` 按基本文件名放入仿真目录。比较完整标准输出，包括最后的换行。上例在冷启动及第一沿分别读到 `0,0` 和 `x,x`，两边随后均读到 `1,0`。将预期互换，首差在第 1 行。若设计要求上电为零，必须用独立的零值预期，而不能将含 X 的回放记为通过。两种模式的差别见[原模型分析](stage-53io.md)。

在 [I/O 包 1.1.0](../extensions/ice40/io_native/package.toml) 中实测自定义顶层 `capture$first`，两种方言都能运行，给 shell 的参数须用单引号保护 `$`。替换 `run.log` 后加 `--check` 得到 `E_STALE_TASK`，恢复原件后重建通过。[乘法包 2.1.0](../experiments/stage135packages/product/README.md)也支持重建，并允许按工程指定周期和寄存器位置。切换到这些包时应重新制锁。

## 在同一工程中查锁定、停钟和时钟对象

```bash
x=target/release/xumi
w=$(mktemp -d)
pll=("$x" extensions --extension extensions/lab/pll_native)
"${pll[@]}" --write-lock "$w/pll.lock"
pll+=(--locked "$w/pll.lock" --trust --run lab.pll:verify
      --tool "iverilog=$(command -v iverilog)" --tool "vvp=$(command -v vvp)"
      --tool "sta=$(command -v sta)")
"${pll[@]}" --input project=examples/stage54pll/project.toml --out "$w/four"
"${pll[@]}" --input project=examples/stage54pll/double.toml --out "$w/two"
"$x" clock_model examples/stage54pll/project.toml \
    --primitive extensions/lab/pll_native/primitive.toml --verify "$w/four/clock"
```

[`clock_model`](../src/commands/clock_model.rs) 根据[工程](../examples/stage54pll/project.toml)及[原语说明](../extensions/lab/pll_native/primitive.toml)建立两个实际 Xumi 模块的标量连接。用 `--out NEW_DIR` 只生成仿真和引脚视图；由上面的任务驱动 Icarus、VVP 与 OpenSTA 2.0.17。末行单独复核原始记录：重建输入与连接，逐类核对参考沿、锁定、派生上升沿和下降沿、沿后 1 ps 接收值及结束时间。再读回时钟周期、波形、派生关系和四个实际引脚网络。

仅支持单个零相位整数倍频、50% 占空比、上升沿接收。包中模型在连续第 3 个参考沿锁定，下一次参考沿缺失 1 ps 后失锁。50 MHz ×4 和 40 MHz ×2 两例分别核对 28、14 次接收值，均与[原工程](stage-54pll.md)逐事件一致。第二个上升沿推迟 1 ps 报 `E_EVENT RISE 2`；回写指向锁定脚及接收端误接参考网络分别报 `E_CLOCK_BINDING`、`E_PIN_BINDING`。该实验模型只含数字行为，引脚库没有传播弧。

## 逐版检查 SG13G2

准备[固定的三份 Liberty](../experiments/sta_probe/ihp/README.md)、Yosys 0.52、同目录 ABC 和 OpenSTA 2.0.17。以下使用 1.3.1；换版时切换扩展目录，换新工作目录并重新制锁。

```bash
x=target/release/xumi
w=$(mktemp -d)
lib=$XUMI_LIBERTY/sg13g2_stdcell
pkg=("$x" extensions --extension extensions/ihp/sg13g2_v131_native)
"${pkg[@]}" --write-lock "$w/sg.lock"
pkg+=(--locked "$w/sg.lock" --trust --tool "yosys=$(command -v yosys)"
      --tool "abc=$(command -v yosys-abc)" --tool "sta=$(command -v sta)"
      --input "fast=${lib}_fast_1p32V_m40C.lib" --input "typ=${lib}_typ_1p20V_25C.lib"
      --input "slow=${lib}_slow_1p08V_125C.lib")
"${pkg[@]}" --run ihp.sg13g2:timing --input source=examples/stage10/PipeAdd.xum \
  --input clock=examples/stage10/p10.xumt --input ports=examples/stage10/ports.xumt --out "$w/pipe"
"${pkg[@]}" --run ihp.sg13g2:clockpaths --input source=examples/clocks/level.xum \
  --input clock=experiments/stage24/generated.xumt \
  --input relation=experiments/stage24/generated.toml --out "$w/bridge"
"${pkg[@]}" --run ihp.sg13g2:dual --input source=examples/stage61/EventMeter.xum \
  --input lib=examples/stage61/Toggle.xum --input budgets=examples/stage63/budgets.xumt \
  --input relation=examples/stage63/related.toml --out "$w/meter"
```

在[隔离复测](../experiments/stage135packages/README.md)中，每版独立综合和检查三个工艺角。每角的单钟、同步链、双主钟分别核对 41、2、62 对起止点，每对各验 min 和 max，无缺项或豁免。同步链的回读只涉及两个同步级。用典型角替换快角文件内容、沿用前一版本锁均被拒绝。

在 EventMeter 增加一个常量输出和一个未用输入后，1.2.0 要求动态端点，返回 `E_PATH`；另两版记录 1 位常量、1 位未用和 12 位动态端口，每角仍有 124 项。三份任务都采用当前原生回读器，同时比较六位和十二位小数的 SDC；[旧版低精度误判](../experiments/stage101/timing/README.md)须在原修订重放。这里的结果不包含布线寄生或跨域协议证明。
