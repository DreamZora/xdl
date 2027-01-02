# 一份 XC7A35T 数据，三种片内设计

编制一次[器件描述](device.toml)，分别交付键值过滤器、双向跨区告警和 1,024 × 18 行存储器。三次调用使用同一份包，切换的是源文件和片内观察点。**输出只有配置数据输入寄存器（FDRI）的载荷，不可烧写。**

从仓库根执行：

```sh
d=experiments/stage194/targets
p="$d/xc7-combined"
out=$(mktemp -d)
xumi device check "$p"
xumi device compile "$p" --out "$out/pack"

xumi implement "$d/xc7-transfer/key_filter.xum" --pins "$p/key_filter.json" \
    --device-data "$out/pack" --seed 1 --out "$out/filter"
xumi implement "$d/xc7-link/peer_alarm.xum" --pins "$p/peer_alarm.json" \
    --device-data "$out/pack" --seed 1 --out "$out/alarms"
xumi implement "$d/xc7-storage/line_store.xum" --pins "$p/line_store.json" \
    --image "DATA=$d/xc7-storage/sparse.hex" --device-data "$out/pack" --seed 1 --out "$out/ram"
```

直接用 `--device-data "$p"` 也可以。三份引脚文件保留原绑定，只把 `part` 改为 `xc7a35tcpg236-1-observation`。用 `device inspect` 在交付字节中查两个不同区域的位：

```sh
xumi device inspect "$out/pack" --image "$out/filter/image.bit" --bit 9526655 --bit 9523436
xumi device inspect "$out/pack" --image "$out/ram/image.bit" --bit 16581644 --bit 16581708
```

- [过滤器](../xc7-transfer/key_filter.xum)默认拒绝键 8，两位应分别为 0、1。另选输出目录并加 `-P CODE=9`，应变为 1、0。
- [跨区告警](../xc7-link/peer_alarm.xum)的两端都使能、都不确认，南报 9、北报 21。加 `-P SOUTH_OK=41` 后，仅北端报警；改动位置却是南端的发送表。
- [行存储](../xc7-storage/line_store.xum)的末行初值是 `30000`，两位都是 1。把初值文件副本的最后一行改为 `10000` 后，第一个查询位清零，第二个不变。

## 怎样分清同一帧里的不同瓦片

按 [X-Ray DB 0a0addedd73e7e4139d52a6d8db4258763e0f1f3](https://github.com/f4pga/prjxray-db/tree/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7)（[CC0](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/LICENSE)）的 35T [列清单](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a35tcpg236-1/part.json)排列 5,408 个实帧，六区末尾各补两帧，每帧 404 字节。每份预期 2,189,680 字节。逻辑位址不计填充和 ECC，每个次帧前进 3,219 位。下表地址和字号从零起。

| 物理区域 | 首帧 FAR | 首帧逻辑起点 | 使用范围 |
| --- | --- | ---: | --- |
| [北端 Y50](../../../../docs/stage-194-xc7-link.md) | `0x00000100` | 231,768 | 字 0、1；两张 A 表及跨区选择 |
| [过滤器 Y25](../../../../docs/stage-194-xc7-bank.md) | `0x00400100` | 9,412,356 | 字 51、52；保留 X0、X1 各四张 O6 表 |
| [南端 Y49](../xc7-link-plan.md) | `0x00400100` | 9,412,356 | 字 99、100；与 Y25 共列，不共位 |
| [地址开关与 RAM 控制](../xc7-storage-plan.md) | `0x00400300` | 9,875,892 | Y0、Y5、Y10 的地址选择，存储位于 Y5 |
| [RAM 初值](../../../../docs/stage-194-xc7-storage.md) | `0x00c00000` | 16,172,256 | 从字 10 起，以四个轴描述九位组、半字、行序、次帧 |

Y25 沿用无前缀的观察点；Y49、Y50 的导体带瓦片名，两条反向组合数据路径穿过 BRKH_INT。每张表都计入同一个 [35T 资源配额](../xc7-quota-plan.md)。本图只提供 12 张表和一处 RAMB18，不从配额推断更多站点。RAM 的 `WEA_TIED` 是整字写入条件，DIP 两位是普通数据，未声明额外硬线或自动奇偶校验。

[预登记和反例](PLAN.md)要求从实际镜像独立恢复连接及行为。三个设计各自交付，不表示已验证在同一电路中互连。未覆盖的区域用零占位，不能据此推断真实默认值。未提供完整外围、装载命令、外接引脚或速度角。
