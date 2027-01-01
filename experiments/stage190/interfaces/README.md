# 从两个字节区分硬接口与等价接线

用本次构建的 `xumi` 从仓库根运行。移到隔离目录时只带可执行文件和这里的 TOML、Xumi 源码与引脚文件，把 `d` 改成这些输入所在的目录。输出目录必须是新路径。

```sh
d=experiments/stage190/interfaces
xumi device check "$d"
xumi implement "$d/packet.xum" --device-data "$d" --pins "$d/packet.json" --opt balanced-2 --out packet
xumi implement "$d/shared.xum" --device-data "$d" --pins "$d/shared.json" --out shared
for mode in serial memory network; do
    xumi implement "$d/sample.xum" --device-data "$d" --pins "$d/$mode.json" --out "$mode"
done
```

[判据与位表](oracle.md)在实现前登记。[器件](device.toml)使用上升沿采样、低有效异步清零，时钟脚和复位脚各有真实开关；所有位置、配置、时延均为本题构造。读取各目录的 `image.bit`，按文件次序看两个十六进制字节：

| 输出 | 预期 | 要区分的行为 |
| --- | --- | --- |
| `packet` | `3d 02` | 第 0 拍就绪，第 2 拍沿前若未建链仍无机会；下一次单拍就绪在两拍后建链时产生一次机会 |
| `shared` | `3d 03` | 新增一拍信用通道，不新增时钟、复位和差分脚 |
| `serial` | `45 0a` | 时钟和数据各占一对脚，普通采样器不能替代 |
| `memory` | `86 04` | 仅选通脚 DP 提供采样沿。此处不验证下降沿或存储阵列 |
| `network` | `05 03` | 通道开关与采样器共用位 8，不占数据通道 |

在 `packet.json` 的副本里给 `interfaces` 添加 `"reserved":["CN"]`。仍将参考钟指定到 CP 时，`implement` 必须报告差分伙伴冲突，不生成交付目录。撤回后在同一输出路径重试，应恢复 `3d 02`。在闸门配置中，位 3 为 1 且位 4 或 5 为 0 会分别打开 `early` 或 `ungated` 旁路。缺少的是复位开关时不能把初值当作 0。

在 Actions 运行 `cargo test --locked --test fabric_interfaces`。[回归](../../../tests/fabric_interfaces.rs)用九档检查发送端的唯一硬解；另以同功能普通寄存器、更快但非专用的时钟路由替换已布通方案，复查原始硬绑定仍能拒绝。详见[接口约束](../../../docs/stage-190-interfaces.md)。
