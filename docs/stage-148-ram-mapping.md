# 第 148 阶段：让整字读新值保留块 RAM

[256 × 16 位队列](../experiments/stage148queue/device/README.md)在同一沿预取下一项并写入新项，需要 `read_new` 在同址时返回刚接受的数据。Yosys 0.52 映射 HX8K，统一使用 `synth_ice40 -nocarry`、不直通配置，旧程序 `3f2e46a8` 的字级 RTLIL 用了 4,096 个存储触发器和 3,979 个 LUT4，未推断出硬 RAM。修订 `3c30b4d2` 改为一块 RAM、43 位外围触发器及 100 个 LUT4。改动只在[字级输出器](../src/rtlil/memory.rs)，不要求改源码或加载厂商包。

## 为什么不能只数存储声明

原图和修复图都含一个 `$mem_v2`。原图在读数据上按位与、或合并，即使没有写掩码，`memory_dff` 也找不到能合并的同步读寄存器。修复后整字写入和读旁路共用写数据，地址相等且写使能有效时才旁路。复位和地址范围仍先约束写使能；停读保持整个旧读值，复位不抹掉存储内容。综合器可以识别同一写入总线和单个命中选择器。独立读写地址、带读使能的 256 深度小例，合并后 `RD_CLK_ENABLE`、`RD_TRANSPARENCY_MASK` 均由 0 变成 1。

不能把四态行为简化成裸的 `we ? data : old`。同址、旧位和写入位均为 1、写使能为 X 时，原合并式得到 X，裸选择器却得到 1。写入数据先以有效写使能与零作选择，保留这一差别；同址转发时，按位或零把 Z 转成 X，异址仍保留原始读位。对[原四态判据](stage-39four.md)的 18 组 931,242 拍，默认和实验输出的原始字级结果均逐位匹配。Yosys 单独执行 `opt_dff` 后，默认输出仍存在原有的未知读使能及后续保持差异，87,496 个沿后结果符合过程式使能预期，不能当作与原始选择器四态等价。

带掩码写仍逐位合并；直接门级仍展开存储；显式的 `experimental-rtlil-forwarding` 仍采样六组状态。非二次幂时不能直接推断硬块：深度 255 的独立端口有额外的越界读零选择器，本次 SV 与字级 RTLIL 的 `memory_dff` 均未合并该读寄存器。器件结果只适用于[逐脚和位流实际检查过的配置](../experiments/stage148queue/device/README.md#修复后的字级-rtlil)。

## 复跑

在仓库根用 Yosys 0.52 检查[整字端口](../tests/storage_maps.rs)。第二组另需 Python 3.11+ 和 Icarus 12.0，使用当前输出而非第 39 阶段历史文件。

```sh
XDL_YOSYS="$(command -v yosys)" cargo test --locked --test storage_maps -- --ignored
cargo build --locked --bin xdl
cargo build --locked --bin xdl --features experimental-rtlil-forwarding --target-dir target/word
python3 -m experiments.stage39four --baseline target/debug/xdl \
  --candidate target/word/debug/xdl --out "$(mktemp -d)/four"
```
