# 52R　把六组缺少块 RAM 模型的工程交给 iCE40

预先固定 [42a](../../docs/stage-42ecp.md) 六组原始输入、工具构建与 25 MHz 单钟要求。使用 [39b](../../docs/stage-39b.md) 的 iCE40 HX1K TQ144 插座。深度 256、512，字宽 16，使用手写旁路 SV、试验 SV 与试验字级。重新核对输入和真实输出摘要、器件工具和模型，按映射、布线、解码位流分别验证。未启用转发的两个默认输出在 39b 两种深度均已超容，列为对照。

另在相同位流上检查 ECP5 边界试验的每种掩码、同址写后下一拍读、关闭读口与恢复、初值分布、全部数据位更新和复位保持。故意注入数据和初值故障。记录模型首次差异、每份真实电路的成本和读口端点。器件切换只替代本轮待验的硬件平台。原始 DP16KD 依然没有可执行的功能证据。

## 从仓库根复现

[实测与边界](../../docs/stage-52ram.md)记录独立判据、每个配置的资源、原始输出模型的冷启动失败和暖复位结果。离线检查只需 Python 3.11+ 和仓库内归档。

```sh
python3 -m unittest discover -s experiments/stage52ram -t .
```

完整重建需设置[阶段 11](../../docs/stage-11.md#行为验证和重跑)工具环境，使用 Yosys 0.52 原样 `cells_sim.v`、Icarus 12.0、nextpnr-ice40 0.9-3 与 IceStorm。每次选择新目录，以下用当前源码构建。复测历史编译器可以在 `26dc4db8419d` 的独立工作树中执行三个 Cargo 命令并使用相同的绝对目标目录。两次 Python 调用均在含 52R 脚本的工作树运行。

```bash
p="$(mktemp -d)"
cargo build --locked --release --bin xumi --target-dir "$p/default"
cargo build --locked --release --bin xumi --features experimental-ram-forwarding --target-dir "$p/forward"
cargo build --locked --release --bin xumi --features experimental-rtlil-forwarding --target-dir "$p/word"
set -- --baseline "$p/default/release/xumi" --forward-sv "$p/forward/release/xumi" \
  --forward-il "$p/word/release/xumi" --jobs 6
python3 -m experiments.stage39b "$@" --out "$p/rebuild" --compare
python3 -m experiments.stage52ram "$@" --build "$p/rebuild" --out "$p/check" --compare
```

第一步重跑十五组综合、布局与仿真。第二步仅接受同一批编译器和工具生成的可信构建目录，逐一检查原始轨迹与输入摘要、物理路径和位流。按 `256_forward_il` 等目录查看 `mapped.log`、`internal.log`、`routed.log`、`warm/routed.log`、`chip.log` 及三份注错目录。两步均报告相对归档的编译器摘要差异，其余字段必须匹配。单独的离线检查不会执行 EDA 或重放新轨迹。
