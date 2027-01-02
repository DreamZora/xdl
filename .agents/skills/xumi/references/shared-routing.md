# 判断逻辑和走线能否共存

在 [schema 2 器件](device-description.md)里，`resources` 指排他位置，`pools` 指可分配容量。按物理资料写约束，不预留固定比例给布线。

例如根表有 `pools = {A = 2, B = 1}`。逻辑站点和开关都能用 `claims = {A = 1}` 申请一份。两条独立通道都经过 A 时，逻辑只能改放 B。若多个记录其实是同一干线的分支，每条都写相同的申请和共享键：

```toml
claims = {A = 1}
share = "X"
```

同键只允许同网同极性共用。开关看输出端的极性，两次反相即使在末端抵消，中间的反相段也不能借用正向出口。站点看单一输出网，输出焊盘看输入网。无共享键则分别扣费。

从仓库根试[完整夹具](../../../../experiments/stage188/README.md)，`x` 为本轮程序，输出用新目录：

```sh
d=experiments/stage188
"$x" implement "$d/pressure.xum" --device-data "$d/pressure" --pins "$d/pins.json" \
    --opt balanced-2 --out pressure-build
```

`image.bit` 应为单字节 `6f`：末位 1 表示逻辑移到 B，输出仍为 `q=a^b` 和 `tap=a`。若报告池超额，先核对实际经过的开关、共享键和默认导通的支路；若报告配置位冲突，按位地址对照逻辑真值和开关写值。搜索预算用尽不代表器件无解，不能通过删掉约束来交付。

若报 `no path between wire`，表示同一网上的引脚落在彼此完全断开的导线组中。用 `device inspect` 对照站点引脚、开关方向和绑定。即使在同组也要检查极性和写位。默认小图枚举器选档时，`optimization.search_trials` 的 `site`、`edge` 分别累计该次排名尝试的站点和入边，包括落选覆盖。复用排名时保留原计数。

若只增加地址列就报搜索预算耗尽，先与原来的小图核对接脚和可达性，不要删除全零帧。活动图小而配置区大时，四次抽样均失败后会回溯位置和路径，仍受复查预算限制。按[原图与全地址对照](../../../../experiments/stage194/targets/xc7-bank/README.md)固定种子 1，核对位置、路由和 20 帧内容；不把失败当成物理无解。
