# 检查与交接器件数据

工程已有器件目录就先用 `xumi device check DIR`。核对 `part`、`package`、`revision` 和工程要求的 `fabric_sha256`。三种输入都可直接给 [implement](implement.md)：具名的 `device.toml`、编制后的 `device.pir.json` 或旧版一对 `device.json` 与 `switches.bin`。不同格式分目录，不能靠器件名推断板级引脚。

在 Xumi 源码根，用示例检查交接：

```sh
d=experiments/stage184/description
xumi device check "$d"
xumi device compile "$d" --out packed
xumi device check packed
xumi implement "$d/examples/demo.xum" --device-data packed --pins "$d/examples/pins.json" --out result
```

`compile` 只读 schema 2 的 `device.toml`。两份检查回执应有相同的 `fabric_sha256`、6 根导线、4 个站点、3 条开关、8 位配置。只需交付 `packed/device.pir.json`，它包含完整源声明、展开器件、连接图和绑定。接收方另备电路和引脚。两个输出目录都须是新目录。

- 示例的 `result/image.bit` 应为单字节 `6e`；将异或换成与，另选新输出目录，应为 `1e`。检查地址脚别只用对称函数：`a & !b` 应为 `4e`；仅对调示例的 `address` 两项应为 `2e`。
- 改声明后可直接用源目录试做。`inputs` 与 `address` 的首项分别是逻辑行号、物理地址的最低位。按物理地址查 `offsets`，再加站点 `base` 得到配置位地址。坏字段、重复位和未知能力须在编制时修正。交接包内容不匹配就从原声明重编，不改派生下标。
- 项目设备包的 `[config].fabric_sha256` 对新格式锁定原声明字节，对旧包锁定 `device.json`。出现旧锁时先审查差异，再决定是否更新设备包配置及[工程锁](project.md)。检查器件不代表时序签核或独立镜像回读。

用 Rust 接入具名包时，保留 `Description` 和当前工程绑定，按[原始声明复核](../../../../docs/stage-184-device.md#rust-中也要保留原始声明)。只传站点与导线图会丢失器件规则，不能用旧的裸图接口生成具名包的镜像。
