# 在 UP5K 上实现一个 8×8 全积

[ice40.product 2.1.0](../../../extensions/ice40/product_native/package.toml) 直接调用同一份 `xumi`、Yosys 及其相邻的 `yosys-abc`，布线时使用调用者指定的 nextpnr-ice40 成品。选用带 [UP5K 组合 DSP 时序弧](../../../docs/stage-53db.md)的版本，关闭 Python 绑定，并提供它对应的 5k 器件数据库。实测 Yosys 0.52、ABC 1.01 和补弧版 nextpnr 0.9。

## 从源文件到时序报告

在仓库根用 Bash。设 `YOSYS`、`ABC` 和 `NEXTPNR` 为上述程序的绝对路径，每个任务使用新目录。审阅清单和输入后再授权执行。旧包 [1.1.0](../../../extensions/ice40/product/package.toml) 的锁仅适用于旧包。

```bash
d=$(mktemp -d)
pkg=(target/release/xumi extensions --extension extensions/ice40/product_native)
"${pkg[@]}" --write-lock "$d/product.lock"
pkg+=(--locked "$d/product.lock" --trust --tool "yosys=$YOSYS")

"${pkg[@]}" --run ice40.product:build --tool "abc=$ABC" --tool "nextpnr=$NEXTPNR" \
  --out "$d/tool"
"${pkg[@]}" --run ice40.product:map --tool "abc=$ABC" \
  --input source=experiments/stage51timing/Product.xum --out "$d/single"
"${pkg[@]}" --run iceproduct --tool "nextpnr=$NEXTPNR" \
  --input "netlist=$d/single/map/mapped.json" --param seed=41 --out "$d/routed"
"${pkg[@]}" --run ice40.product:external --tool "abc=$ABC" \
  --input source=examples/stage59/Product.xum -P MODE=2 -P STAGES=3 --out "$d/pipe"
```

- `build` 验收现成的布线工具：先跑架构数据库自检，再映射和布线包内[补码乘法器](../../../extensions/ice40/product_native/probe.xum)，要求 SDF 含高低位组合弧。旧版从源码编译 nextpnr 的步骤属于工具准备。
- `map` 用硬块映射同符号的 8×8 全积，交付 `map/mapped.json`、`map/mapped.v` 和 `map/report.json`。如需纯门级对照，可直接用 `xumi mapping SOURCE --target extensions/ice40/product_native/up5k.toml --logic --yosys "$YOSYS" --abc "$ABC" --out DIR`。
- `iceproduct` 是 `ice40.product:place` 的别名。默认 UP5K-SG48、50 MHz、自动布局、16×16 组合旁路、两端共 32 个同步清零寄存器，种子 41。Yosys 核实单元边界。`xumi placement` 按[包内配置](../../../extensions/ice40/product_native/placement.toml)检查打包前后的实际引脚、控制位和时序路径。查 `setup.json` 的最差建立裕量和 `paths.json` 的逐脚分量；结构检查不能代替逐位功能回放。
- 对[显式多级流水](../../../docs/stage-59.md)用 `external`。[目标配置](../../../extensions/ice40/product_native/external.toml)选用 Yosys 的乘法映射表，跳过可选的 DSP 寄存器合并，检查实际旁路参数。它不改变源码延迟；多级网表不能交给单拍 `place`。

## 固定位置、调整周期和复查交付

沿用上面的 `pkg`、`d` 和 `NEXTPNR`，把 `ICESTORM` 指向[固定的源码树](../../stage53db/README.md)。工程的 `period_ps` 是正整数，单位 ps。显式工程要同时给出与包匹配的时序表。

```bash
place=("${pkg[@]}" --run iceproduct --tool "nextpnr=$NEXTPNR"
       --input "netlist=$d/single/map/mapped.json"
       --input "timing=$ICESTORM/icefuzz/timings_up5k.txt")
"${place[@]}" --param layout=cluster --input target=experiments/stage54dsp/product.toml --out "$d/fixed"
"${place[@]}" --param layout=dual --input target=experiments/stage53dsp/product.toml --out "$d/dual"
"${place[@]}" --param layout=dual --input target=experiments/stage53dsp/product.toml --out "$d/dual" --check
```

`auto` 不固定位置。`cluster` 按明确位置约束使用完整旁路；`dual` 将同一运算放到双 8×8 模式的低半部，**仍只计算一笔乘积**。两者接受[逐个位置](../../stage54dsp/product.toml)或[旧网格](../../stage53dsp/product.toml)。符号、补位、布局标签、引脚顺序或时序表不匹配时拒绝结果。

种子 41 下，无符号三种模式的 204 条有效路径各自获得 **+4,370 / +3,873 / +5,723 ps** 建立裕量。将 `dual` 工程的 `period_ps` 改为 12000，实测 **−2,277 ps**。要保留违例报告以便定位，直接调用以下命令，负裕量返回 1 并写出报告，输入或证据不合法返回 2。补码旁路受包内 50 MHz 上限约束，19,999 ps 在布线前即被拒绝。

```bash
target/release/xumi placement "$d/single/map/mapped.json" \
  --target experiments/stage53dsp/product.toml --layout dual --seed 41 \
  --profile extensions/ice40/product_native/placement.toml \
  --timing "$ICESTORM/icefuzz/timings_up5k.txt" --nextpnr "$NEXTPNR" --out "$d/paths"
```

## 独立复测

[宿主验收器](check.py)仅供开发复测。在原生任务外，使用 Python 3.11+、[固定版本的 IceStorm 源码](../../stage53db/README.md)、Yosys 安装中的原始 `ice40/cells_sim.v` 和 Icarus Verilog 12.0。下例另需把 `ICESTORM`、`IVERILOG` 和 `VVP` 指向本地源码目录及两个可执行文件。

```bash
python3 -m experiments.stage135packages.product.check \
  --xumi target/release/xumi --work "$(mktemp -d)" --icestorm "$ICESTORM" \
  --yosys "$YOSYS" --abc "$ABC" --nextpnr "$NEXTPNR" --iverilog "$IVERILOG" --vvp "$VVP"
```

通过[联合隔离入口](../isolate.py)在无仓库、Python 和网络的环境中执行上述四个原生任务，宿主单独核对 SDF 和流水行为。单拍两例各用 1 个 `SB_MAC16` 和 32 个 `SB_DFFSR`。[逐脚复算](../../stage53db/audit.py)从器件表核对 SDF 的每条 DSP 数据弧，再结合互连和寄存器延迟核对 16 个捕获端点。按 nextpnr 截断至整数 ps；补码例对 DSP 弧向上取整时最慢路径增加 1 ps。

| 输入 | DSP 数据弧 | 有效路径 | 最慢路径 | 20 ns 建立裕量 |
| --- | ---: | ---: | ---: | ---: |
| 无符号，map → iceproduct | 460 | 204 | 15,630 ps | +4,370 ps |
| 补码，build 探针 | 792 | 280 | 15,709 ps | +4,291 ps |

将无符号网表的 `A_SIGNED` 单独改为 1，布线前即拒绝；恢复后可在原输出路径完成布线。另在宿主用依赖 libpython 的原版 nextpnr 0.9-3 反测，任务因缺少 `A_0 → O_0` 弧拒绝。未签核保持、复位恢复、I/O 或实板时序。

`external` 的[逐级声明](../../../examples/stage59/Product.xum)用补码、三级中间寄存器，[移位写法](../../stage59packed/Product.xum)用无符号、两级中间寄存器，分别增加 48 和 32 个普通 `SB_DFF`。两份实际 `mapped.v` 各按[独立算术历史](../../stage59dsp/replay.py)核对 65,567 拍、196,702 个观察点，覆盖全部 65,536 对输入、运行中复位和非采样沿。此处的多级回放针对映射后网表。
