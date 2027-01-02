# K17、L17 经过一张表，输出可从 M19 换到 M18

这里给的是 XC7A35T-1、CPG236 的四个真实焊球。取 `a=0,b=1`：默认输出 `a & !b` 为 0；静态设置 `CHANGE=true` 后，异或输出为 1。输入交换时保持同一逻辑函数，焊球上的含义随之交换。

从仓库根运行。只给单个 Xumi 和显式器件描述，不依赖提取脚本、其他 EDA 或已完成的布线：

```sh
d=experiments/stage194/targets/xc7-io
out=$(mktemp -d)
xumi device compile "$d" --out "$out/pack"
xumi implement "$d/qualify.xum" --device-data "$out/pack" --pins "$d/pins.json" \
    --seed 1 --out "$out/base"
sed 's/M19/M18/' "$d/pins.json" > "$out/other.json"
xumi implement "$d/qualify.xum" --device-data "$out/pack" --pins "$out/other.json" \
    --seed 1 --out "$out/moved"
xumi device inspect "$out/pack" --image "$out/moved/image.bit" --bit 9278972 --bit 9282184
```

输出脚的 T1 非反相位：原稿 `0,1`，换到 M18 后 `1,0`。读回还要核实 HARD0 到 T 的整条使能路径，不能把位是否传输当作值。更换逻辑时另加 `-P CHANGE=true` 并另选输出目录。四个焊球按单端 LVCMOS33 数据用途建模，不推论实际电路板接法。

[路径和反例](../xc7-io-plan.md)采用 [Project X-Ray DB 0a0addedd73e7e4139d52a6d8db4258763e0f1f3](https://github.com/f4pga/prjxray-db/tree/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7)（[CC0](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/LICENSE)）中的料号表、网格、相邻线对、站点、位表和固定连接。位址是扣除每帧 13 位 ECC 后的配置地址；主帧顺序沿用[全地址示例](../xc7-bank/README.md)。输入输出的模式、固定资源及选择位在 [device.toml](device.toml) 中声明，未选的其他区域留白。输入列表与表地址均按 A1 到 A6 的自然顺序。实际只能接到 A3、A5，交付网表的有效输入应为 `I2`、`I4`，无需将它们人工移到前两位。另四个脚未接入信号，要求其全部电平组合得到相同的逻辑结果。

每份文件仅是 2,189,680 字节的 FDRI 数据。未覆盖其余焊球、模式、启动命令和完整 −1 时序，不能据此判定未配置的电路处于安全状态。**不可烧写。**

## 独立检查

在仓库根另执行以下命令；实际构建和验证选用手动 Actions 的 `validation=pir`，不是向实板发送命令。

```sh
python3 -B -m experiments.stage194.targets.xc7_io target/release/xumi "$out/check-io"
cat "$out/check-io/report.json"
```

[读取器](../xc7_io.py)从锁定的公开表查所有启用的路由选择，包括不在生产窗口中的其他候选驱动。先独立恢复实际的焊球、输出使能、真值和正反相，再拿布局对照。宿主机只为读公开表联网；每次交付使用原有 Linux 隔离入口。报告的 `missing_delays` 列出上游有向边中没有延迟的项；未提供完整速度角时，整条路径仍未验证。

## 对照旧脚序，强制交换两条路线

复跑需要含 [`944fff30`](https://github.com/DreamZora/xumi/tree/944fff3064e48f841b178404edd91c60bc7a6bd6c05288b31be9c81f1c911d63) 的完整 Git 历史，供宿主[读取旧器件数据](../../../evidence.py)。当前描述的编制与交付不需要 Git。报告的 `prior.deliveries` 记录旧列表，`deliveries` 是自然脚序；两者同名的十对交付应有相同的物理选择与镜像。原始报告见[首次接线窗口](evidence/53242211922/report.json)。

另读 `limited`：去掉 K17 通向 A3 的选路后，同一份 `a & !b` 应从 `I2=K17, I4=L17` 改为 `I2=L17, I4=K17`。这时若漏改真值，尽管焊球和 ECC 仍正确，物理第 4 行就会出错。继续断开 K17 唯一剩余的入口，原生交付应拒绝；恢复描述后网表、布局和镜像应与原稿相同。

### 不改器件包复现断路

沿用[具名禁用条件](../../../stage188/disabled.md)，保留上面的删边对照。另在同一份自然顺序的编制包和同一份 K17、L17、M19 接脚中加入 `"disabled_switches":["INT_L_X2Y25.IMUX_L0.EE2END0"]`。要求交付文件与删边版的 2,189,680 个字节完全相同，逐位确认 64 行和真实路由。再加入 `INT_L_X2Y25.IMUX_L9.EE2END0` 时失败；撤回两个禁用项，核对原件。不能删掉图上真实选择或修改焊球来满足这一组。
