# 器件制包与交接：公开验收条件

起点 `31237d12`，复用[具名夹具](../description/README.md)和[已登记的 PIR 反例](../../../docs/studies/pir-regressions.md)。这是制包入口的预登记；独立作者题另行冻结。以下均由 Actions 在仓库根运行，最小入口为 `cargo test --locked --test fabric_device_cli --test implement`。测原生程序时只需要本轮的 `xumi` 和显式数据目录。

```sh
d=experiments/stage184/description
xumi device check "$d"
xumi device compile "$d" --out packed
xumi device check packed
xumi implement "$d/examples/demo.xum" --device-data packed --pins "$d/examples/pins.json" --out result
```

1. 编制前仅提供 `device.toml`。移走原目录，把编制包单独交给实现端。应有 6 根导线、4 个站点、3 条开关、8 位配置。首条边从导线 0 到 2，置位地址 4，延迟 7 ps；第二条边从 1 到 3；第三条从 4 到 5。异或应生成 `6e`。原目录不应参与读取，镜像、布局、工程、板约束都不进入包。重复编制不能覆盖旧包。
2. 直接输入与交接后输入共用工程 `[config].fabric_sha256`：锁定原始声明的字节，不能只锁名称或修订号。仅把地址顺序从 `high,low` 换为 `low,high`，名字与修订不动，两种入口都须拒绝旧锁；按新数据更新锁后，非对称函数 `a & !b` 的镜像应从 `4e` 变成 `2e`，撤回答案为 `4e`。
3. [VPR 的开关编号约束和参数漏用风险](../../../docs/studies/pir-regressions.md#从上游问题到-xumi-判据)在这里对应转交时混用不同图的下标和旧字段。原始声明不动，分别替换编制包中的器件修订、绑定下标、目标导线或写入表，不能信任包内的声明摘要或让无效下标进入求解。损坏版本、截断、重复字段、混合两种输入也须拒绝，恢复后重试。源声明中的未知配置字段必须在发布前拒绝。
4. 原始 schema 1 仍按 `device.json` 绑定 `switches.bin`；检验旧摘要和校验失败后恢复。旧包可直接检查和实现，无需编制。既有[单字节实现](../../../tests/implement.rs)和四个真实器件回归分别记录。
