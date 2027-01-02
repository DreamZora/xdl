# XC7A35T：时钟从 L17 到 AFF，数据从 AQ 返回

[四焊球实验](../experiments/stage194/targets/xc7-stepdown-plan.md)只能区分组合方程。这个[新包](../experiments/stage194/targets/xc7-feedback/device.toml)把时钟接入区域或全局网，让 K17 控制状态，输出取自寄存器，反馈也取自同一寄存器。先验风险和上游修订见[实验登记](../experiments/stage194/targets/xc7-feedback/README.md)。输出只有观察字流，**没有 START，不可烧写**。

## 用同一包切换时钟与复位通路

在全新输出目录试用。第一条实现从源描述直接生产，第二条只接收编制包。示例用专用同步控制、上升沿、全局时钟，清零有效后的每个无命令采样沿都应翻转一次。

```sh
p=experiments/stage194/targets/xc7-feedback
xumi implement "$p/sync_toggle.xum" -P LEVEL=0 --pins "$p/pins.json" \
    --device-data "$p" --seed 1 --out target/xc7-aff-direct
xumi device compile "$p" --out target/xc7-aff-pack
xumi implement "$p/sync_toggle.xum" -P LEVEL=0 --pins "$p/pins.json" \
    --device-data target/xc7-aff-pack --seed 1 --out target/xc7-aff-packed
```

- 将 [pins.json](../experiments/stage194/targets/xc7-feedback/pins.json) 中的 `regional` 改为 `global`，信号从 HROW 直接进入 BUFHCE_X0Y8。单改采样沿要在原文件副本中把 `rising(clk)` 改为 `falling(clk)`。两条时钟支路共用叶节点及 CLB 时钟反相选择。
- 改用 [data_toggle.xum](../experiments/stage194/targets/xc7-feedback/data_toggle.xum)，同时把禁用项 `INT_L_X2Y25.IMUX_L9.EE2END0` 改为 `INT_L_X2Y25.BYP_ALT1.EE2END0`。此时 K17 经过 A5 参与 LUT 运算，AFF 不用 SR。专用控制方案则经两次 BYP 转接到 CTRL_L0，A5 不接。两者都允许 `LEVEL=0` 和 `LEVEL=1`。
- 输出改为 M18 必须新增北行一段并更换驱动、使能与数据源。两种输出都用 AQ 到 A3 的反馈，禁止把 O6 直接送入焊球。

## 独立核对方法

在 Actions 的 `pir` 中接续同版 `xc7_stepdown`，复用它已核实身份的 X-Ray 读取器和 `part.yaml`：

```sh
python3 -B -m experiments.stage194.targets.xc7_feedback target/release/xumi \
    "$RUNNER_TEMP/hardware/xc7-feedback" "$RUNNER_TEMP/xray"
```

[验收程序](../experiments/stage194/targets/xc7_feedback.py)把两个时钟、两种沿、两个控制入口与两种控制值完全交叉，另做 M18 迁移、直接交付与恢复。每次先从上游 bitread 的实际帧转储恢复寄存器模式和完整真值表，再由两个可能的上电状态出发回放 21 次事件。语言仿真在首次有效沿前必须输出未知。对照原生报告时逐网核对开关归属、表脚、反馈和站点，不能用成功退出代替行为。

[拓扑核对](../experiments/stage194/targets/xc7-feedback/topology.py)从固定版 tileconn、tile 类型和封装表查真实导体、方向与常量来源；[反解](../experiments/stage194/targets/xc7-feedback/readback.py)从全套选源编码查唯一解，不从生产包读取位址。将上游对整列十二个使能的策略与本次相邻四个使能的策略作差，预期多八位；其拒绝仅表示不符合本次写入合同。所有故障注入均重算帧 ECC 和命令 CRC。此实验不能判定硅上启动所需的额外配置、时钟锁定、电气条件或时序收敛。
