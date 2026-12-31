# 第 39a 阶段　字级 RTLIL 的同步读口与器件映射

**开启 `experimental-rtlil-forwarding` 后，读新值的整字写和掩码写都从 4,112 个触发器恢复为一块 RAM 加外围逻辑。** 在 [256 × 16 位存储器](../experiments/stage36a/Ram.xum)上，16 组中使用块 RAM 的组数从 8 增至 10。其余 14 份输出逐字节不变，各自重新综合、仿真。仍有 6 组使用 4,112 个触发器，包括全部直接门级输出、双 RTL 的掩码读新值。

[事前约定](../experiments/stage39a/README.md)在 `27afba7`，候选实现见 [Rust 输出器](../src/rtlil/memory.rs)的 `db05971`。沿用第 38 阶段默认程序，候选只开启字级试验。两程序的 SHA-256 前缀分别为 `0ddc223b`、`001777a7`。默认重建的完整报告与第 38 阶段逐字节一致，与 [36c 归档](../experiments/stage36c/results.json)仅编译器摘要不同。候选在两个独立目录全量重建，报告逐字节一致。

## 映射结果

下表每格为 **SB_RAM40_4K / FF / SB_LUT4**。数值来自 [39a 重建记录](../experiments/stage39a/results.json)与本轮重跑的[默认矩阵](stage-36c.md)。双 RTL 结果相同，合列显示。

| 语义与写入 | SV、Verilog 各自 | 默认字级 | 候选字级 | 直接门级 |
| --- | ---: | ---: | ---: | ---: |
| 读旧值，整字 | 1 / 43 / 29 | 1 / 43 / 29 | 1 / 43 / 29 | 0 / 4112 / 3981 |
| 读旧值，掩码 | 1 / 73 / 75 | 1 / 73 / 60 | 1 / 73 / 60 | 0 / 4112 / 8089 |
| 读新值，整字 | 1 / 18 / 29 | 0 / 4112 / 3891 | **1 / 78 / 67** | 0 / 4112 / 3909 |
| 读新值，掩码 | 0 / 4112 / 8032 | 0 / 4112 / 8026 | **1 / 123 / 127** | 0 / 4112 / 8048 |

整字读新值的默认双 RTL 已经能推断块 RAM。此时选择候选字级会多用 60 FF、38 LUT。掩码读新值若与[第 36d 阶段的双 RTL 试验](stage-36d.md)比较，字级多用 17 FF、少用 5 LUT。36d 与本次独立启用的试验使用不同保持结构。不能据此认定一种输出在其他规模、器件或时序约束下更好。保留 [F30](language-feedback.md#f30-同步读口的推断与硬件代价) 的目标代价复核。

## 读口为什么能合并

[审计程序](../experiments/stage39a/word.py)按网号检查连接。原始 RTLIL、`coarse` 前、`map_ram` 前和最终映射各用独立的 Yosys 进程。正式综合只读 Xumi 直接导出的文件。

1. 默认读新值时，旧字直接送到 `$and.A`、`$mux.A`。Yosys 0.52 未能合并输出寄存器。候选将旧字单独送入 `$sdff.D`，合并操作移到寄存器之后。
2. `memory_dff` 在两种写法下都合并了这个旧字寄存器。进入 `map_ram` 前仅有一个 8 位地址、16 位数据的同步读口和一个同步写口，共用上升沿。读口同步复位优先清零，`RD_TRANSPARENCY_MASK`、`RD_COLLISION_X_MASK` 均为 0。物理存储提供旧字，外围逻辑负责同址合并。整字写的 16 个使能使用同一根线，掩码写保留 16 根。
3. 候选的 `RD_EN` 与最终原语的 `RCLKE` 均恒为 1。外部 `re` 与前一读值分别进入 `re_q`、`previous_q`，最后一级选择器在关读时返回前值。关读期间仍能写入，读延迟仍为一拍。读使能未知时的行为需区分优化步骤，见[四态对照](stage-39four.md)。
4. 两组候选字级网表各有 27 条线、17 个单元。逐一核对 `netmap`、RTLIL 行号、Yosys 的 `src` 属性、连接和位宽。六个同步清零寄存器中，`old_q`、`same_q`、`previous_q`、`re_q` 回到 Xumi 第 10 行读口，`data_q`、`lanes_q` 回到第 11 行写口。原始读口寄存状态由 W 位变为 4W+2 位，16 位时增加 50 位。最终映射还会合并同源位，并为器件写入时序增加逻辑。

## 激励、初始化与故障

[运行器](../experiments/stage39a/__main__.py)使用 [36c 的独立数组模型](../experiments/stage36c/__init__.py)。每种构建的 16 组分别执行解释器与映射原语仿真，另对 4 份原始字级网表直接导出 Verilog 回放。每组 1,034 拍，除初次复位前外核对沿前和沿后，共 2,067 个 16 位值。各路径与预期一致。把同址读新值当作旧值时，两组均在第 258 拍沿后首次出错。

- 对全部字级网表分阶段核对 4,096 位逻辑初值及未知的读口上电值。候选构建映射出 RAM 的 10 组逐一按[物理位序](../experiments/stage36a/audit.py)核对 16 个 256 位初值字段。每组启动时读取全部地址，结尾反向扫描。没有用复位清空数组。
- 对两份候选字级映射后的 Verilog 各翻转 `INIT_A` 第 221 位，对应地址 173 数据位 11。第 175 拍沿后读值由 `0x45bc` 变为 `0x4dbc`。整字写共出现 2 处不同，掩码写因保留未写位、关读保持等共出现 8 处，最后一处为第 862 拍沿前。[离线单测](../experiments/stage39a/test_matrix.py)从损坏的逻辑镜像独立重建完整轨迹并核对摘要。
- 本表只含已知输入的 HX 数字映射。覆盖范围到原语模型，布线与位流另见[封装引脚试验](../experiments/stage39chip/README.md)。未检查毛刺、同一仿真时间步内的瞬变、功耗或任意下游时序。

## 从仓库根复测

离线核对只需 Python 3.11+。全量使用 [36a 环境](stage-36a.md)中的 Yosys、ABC 0.52、Icarus 和 vvp 12.0。两种程序分开构建，保持双 RTL 旁路关闭。工作目录分别在 `target/stage36c` 和 `target/stage39a`，保留原始输入、快照、器件网表和每次观测。

```sh
set -eu
python3 -m unittest discover -s experiments/stage39a -t .
cargo build --locked --release --bin xumi
cargo build --locked --release --bin xumi --features experimental-rtlil-forwarding --target-dir target/word
log=$(mktemp target/ref39a.XXXXXXXX)
python3 -m experiments.stage36c --compiler target/release/xumi --jobs 5 > "$log"
python3 -m experiments.stage39a --baseline target/release/xumi --candidate target/word/release/xumi \
    --reference "$(tail -1 "$log")" --jobs 6
```

`--reference` 需要本次默认重建的报告和同目录的中间产物。默认报告与 36c 归档只允许编译器摘要不同。试验命令末尾加 `--compare` 还会对照归档的全部字节，包括程序和默认报告的摘要。编译程序变更后须分开核对 `inputs` 和 `cases`。
