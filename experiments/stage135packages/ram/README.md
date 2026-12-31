# HX1K-TQ144：从 Xumi 的一次写入到 RAM 物理写沿

[ice40.ram 2.0.0](../../../extensions/ice40/ram_native/package.toml) 用同一份 256×16 镜像核对综合、布局布线和解包结果。以[事件日志](../../stage112/before/try1.xum)为例，接受写请求后，实际 RAM 在**下一拍**写入；即使下一拍复位，这笔写入也不能丢。

## 从仓库根运行

先构建本次 `xumi`。显式设置 `XUMI_ICE_ROOT` 为含 `share/yosys` 和 `share/fpga-icestorm` 的目录，`NEXTPNR` 指定带 HX1K 数据且不依赖 Python 的 nextpnr-ice40。其余工具由下列 Bash 命令解析到绝对路径并传入。不需要 `icebox_vlog`。检查包与外部输入后再授权 `--trust`，不要沿用 [1.1.1](../../../extensions/ice40/ram/package.toml) 的脚本锁。

```bash
x=target/release/xumi
w=$(mktemp -d)
p=experiments/stage135packages/ram
src=experiments/stage112
img=experiments/stage36a/data.hex
share=$XUMI_ICE_ROOT/share
ram=("$x" extensions --extension extensions/ice40/ram_native)
"${ram[@]}" --write-lock "$w/ram.lock"
ram+=(--locked "$w/ram.lock" --trust --tool "yosys=$(command -v yosys)")
"${ram[@]}" --run ice40.ram:map --tool "abc=$(command -v yosys-abc)" \
    --input "source=$src/before/try1.xum" --input "image=$img" --out "$w/hard"

sim=(--tool "iverilog=$(command -v iverilog)" --tool "vvp=$(command -v vvp)"
     --input "model=$share/yosys/ice40/cells_sim.v")
ram+=("${sim[@]}" --input "image=$img" --input "netlist=$w/hard/map/mapped.json")
"${ram[@]}" --run ice40.ram:inspect --out "$w/inspect"
"${ram[@]}" --run ice40.ram:timing --param seed=41 --tool "nextpnr=$NEXTPNR" \
    --tool "icepack=$(command -v icepack)" --input "pcf=$src/pins.pcf" \
    --input "sdc=$p/clock.sdc" --input "table=$share/fpga-icestorm/chipdb/timings_hx1k.txt" \
    --out "$w/route"

"$x" extensions --extension extensions/ice40/io_native --run ice40.io:replay --trust \
    "${sim[@]}" --input "netlist=$w/route/routed.v" --input "bench=$p/replay.v" \
    --input "expected=$p/expected.txt" --out "$w/replay"
cat "$w/inspect/inspection.json" "$w/route/coverage.json" "$w/replay/run.log"
```

- `map` 将 `image` 绑定到 `init DATA`，只接收 `read_old`；支持 `--lib FILE` 和 `-P NAME=VALUE`。镜像为 256 行、每行 1 至 4 个十六进制数字，路径不含空格。仅做其他镜像名或不带初始化的映射时，直接用 `xumi mapping`、[同一 profile](../../../extensions/ice40/ram_native/hx1k.toml) 和 `--require ram`。
- `inspect` 检查唯一的上升沿硬块、公共读写时钟、16 个读数据位及全部 `INIT` 位。保留综合后的原始引脚连接 `ram.il`，避免工具自动补值掩盖缺脚。
- `timing` 接收物理 PCF 与主时钟 SDC。看 `report.json` 中的同域建立估算和关键路径；`arcs.csv` 分开列出 1 ps SDF 原值与器件表的最小、典型和最大值。例如 WDATA_3 的工具默认建立/保持为 100/0 ps，器件表最大值为 161.31/35.0673 ps。没有据此重算所有路径，也没有导入 Xumi 的 I/O 预算；保持、板级 I/O 和偏斜未签核，故 `coverage.json` 标记 `incomplete`。
- 解包后按实际站点核对 4,096 位初值。[回放](replay.v)另外在布线网表的原始数字模型上观察物理写沿和沿前、沿后输出；它不从位流重建完整电路。

## 复测证据

Yosys 0.52、nextpnr-ice40 0.9、Icarus 12.0、IceStorm，25 MHz、种子 41。隔离环境仅提供候选程序、原生 EDA 及其依赖、显式包和输入。单模块使用 60 个 LUT4、59 个触发器、1 块 RAM，X10/Y5，工具估算 228.938 MHz。另一份 V2 有符号顶层加 V1 无符号子模块位于 X10/Y7，工具估算 214.684 MHz。两例各核对 104 项 SETUPHOLD 和 16 条 IOPATH；774 拍接受 257 笔写入，看到 257 次有效物理写沿，其中 1 次落在复位沿。

[宿主复测](check.py)还检查失败后在同一路径恢复。直接门图得到 3,993 个 LUT4 和 4,128 个触发器，未得到 RAM，不能通过硬块检查。改为 `read_new`、截短 WDATA、删除 WE、改动第 173 字第 11 位（`INIT_A[221]`）及收紧周期至 1 ns 均被拒绝。拉低 WCLKE 后在第 259 拍首次检出漏写。

```bash
python3 -m experiments.stage135packages.ram.check --xumi "$x" --work "$w/check" \
    --yosys "$(command -v yosys)" --abc "$(command -v yosys-abc)" --nextpnr "$NEXTPNR" \
    --iverilog "$(command -v iverilog)" --vvp "$(command -v vvp)" --icepack "$(command -v icepack)"
```

宿主验收器按 Yosys 所在前缀取上述 `share` 目录。日常调用只需第一段命令。
