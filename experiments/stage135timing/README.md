# 原生时序复测

在仓库根运行。先用空环境的 Rust 入口测试检查单钟 SDC 导出、错误和重读。再将 Linux 原生工具加入宿主 PATH，用 [固定修订的三角 Liberty](../sta_probe/ihp/README.md#复现) 做实际映射及回读。

```sh
cargo test --locked --test native_timing --test native_coverage
cargo build --locked --release
XUMI_LIBERTY="$libs" bash experiments/stage135timing/recheck.sh target/release/xumi
```

[隔离驱动](recheck.sh) 需要 Bash、GNU coreutils、sed、awk、grep、jq、ldd 和允许用户命名空间的 bwrap。实测 Yosys 0.52（`bin/yosys` 同前缀的 `share/yosys/*.v`）、yosys-abc、OpenSTA 2.0.17 与 `/usr/share/tcltk/tcl8.6`。可传第二个参数指定含四份目标 TOML 的目录，默认 `extensions/ihp/sg13g2_v131_native`。用此包的常量分类规则验证 Recovery。

脚本只挂载所需工具、运行库与数据，在无网络、无仓库、无 Python 的空环境中从原始 Xumi 出发。宿主 jq 检查报告，每行分别输出顶层、状态、三个角的实测数、豁免数和违例数合计。负例只打印预期错误码。

- [单钟](../../docs/stage-15.md#实测)：10 ns 建立和保持都通过；收紧周期与仅改变输出最小延迟须分别出现 16 项建立和 5 项保持违例。掩码 RAM 逐角检查 64 项并核对四个字位寄存器。
- [跨域](../../docs/stage-24.md#实测结果与反例)：未知关系即使有正裕量也返回 3；首级豁免保留第二级；外接二分频板核对实际连接、两个时钟及参考沿。
- [同步复位预算](../../docs/stage-63.md)：双主钟工程按实际引脚和控制负载独立清点，禁止掩盖复位路径。[常量端点](../../docs/stage-67area.md)要区分复位后常量和未用输入。
- 缺预算、将一组寄存器输入接到另一侧、误豁免第二级、删掉一条逐路径查询记录均须拒绝。修复后重新执行、核对报告与归档。

另按[布线与模型复测](coverage/README.md)验证真实 nextpnr 产物和 Icarus/Yosys 模型展开。命令含义与限制见[用户说明](../../docs/stage-135-timing.md)。
