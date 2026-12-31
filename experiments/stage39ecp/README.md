# 39b · ECP5 分布式存储与下游路径

## 事前判据

沿用 [39b 的普通 Xumi 和独立预期](../stage39b/README.md)。16 位逐位掩码，深度 8、256、512 共用镜像和逐沿激励，追加 16 和 32 刚好覆盖分布式存储的单行组与上下两组地址。每档分别测默认 SV、默认字级 RTLIL、手写旁路 SV、36d 可选 SV、39a 可选字级 RTLIL。不能根据名字或容量在编译器中选择策略。

- 先记录 Yosys 默认 `synth_ecp5` 的实际单元。仅认可 Icarus 直接加载 Yosys 随附的真实数字模型。若出现只有黑盒的 `DP16KD`，该路径保留未验证，另列 `-nobram` 的分布式存储结果。不得用自制理想模型、补齐初值或换配置冒充原路径。按位掩码会影响分片数量，容量档不能当作已推断块数。
- 每种支持的配置都从实际映射网表运行，共用测试台对照 q 和 delayed 的沿前、沿后精确位值。核对各地址初始化、掩码碰撞、停读、异址并发、复位屏蔽和保留。修改真实网表的初值或数据连接，要求原判据定位首差。
- 分列 RAM、寄存器与逻辑单元。核对全部 16 个下游寄存器，检查读值的实际发起端和沿途逻辑，区分逻辑级数、布局布线实测路径与全局时钟上限。没有路径覆盖时明确标记。模型适用范围仅限本次数字配置，布线不代表板级实测。构建和模拟性能由 39b 另测。

## 从仓库根复测

[结果和边界](../../docs/stage-39ecp.md)分开列出 25 组分布式数字模型与 6 组块 RAM 路径。用 Python 3.11+ 复核归档和 HX1K 的共同样本。

```sh
python3 -m unittest discover -s experiments/stage39ecp -t .
```

完整重建沿用 [R8 固定工具和数据库](../../docs/stage-r8-board.md)。把 Yosys、Icarus、nextpnr-ecp5 放在 PATH 中。使用本地解包的 nextpnr 时同时设置 XUMI_ECP_ROOT 并安装 bwrap。下列命令分别生成三个候选，输出目录须尚不存在。

```sh
cargo build --release --locked --target-dir target/39ecp/base
cargo build --release --locked --features experimental-ram-forwarding --target-dir target/39ecp/rtl
cargo build --release --locked --features experimental-rtlil-forwarding --target-dir target/39ecp/word
python3 -m experiments.stage39ecp --compiler target/39ecp/base/release/xumi \
  --rtl target/39ecp/rtl/release/xumi --word target/39ecp/word/release/xumi \
  --out target/39ecp/run --jobs 4
```

`result.json` 记录工具和编译器摘要。仅在复用完全相同的工具和二进制时加 `--compare` 做全表核对。每组目录保留输入、镜像、映射 JSON、数字模型轨迹、物理网表和详细时序。`native` 是默认综合，只有它使用黑盒时才另建 `distributed`。两者共用同一份 SV 或字级 RTLIL。归档中 `sink_ps` 按位 0 到 15 排列，`worst_arcs_ps` 依次记录时钟到输出、首段布线、各对组合与布线、建立时间。
