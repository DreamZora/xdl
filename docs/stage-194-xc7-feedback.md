# XC7A35T：时钟从 L17 到 AFF，数据从 AQ 返回

[四焊球实验](../experiments/stage194/targets/xc7-stepdown-plan.md)只能区分组合方程。这个[新包](../experiments/stage194/targets/xc7-feedback/device.toml)把时钟接入区域或全局网，让 K17 控制状态，输出取自寄存器，反馈也取自同一寄存器。先验风险和上游修订见[实验登记](../experiments/stage194/targets/xc7-feedback/README.md)。输出只有观察字流，**没有 START，不可烧写**。

## 实测：换时钟通路不改变采样结果

2027-01-02 UTC · [Actions 53313691404](https://github.com/DreamZora/xumi/actions/runs/53313691404) · Xumi 0.1.0-alpha.1 `b8f04b7f` · X-Ray `c9f02d85`、器件库 `0a0added` · [逐稿读回](../experiments/stage194/targets/xc7-feedback/evidence/53313691404/report.json) · [输入、交付物与事件原件](../experiments/stage194/targets/xc7-feedback/evidence/53313691404/original.tar.xz)

**19 份交付，17 种不同的配置。** 16 份为 M19 上的全组合，另一次把输出换到 M18；直接读描述和撤回后再读编制包都复现了首种配置，电路、布局和报文逐字节相同。每份报文 2,189,764 字节，`bitread -C` 读回 5,408 帧、546,208 个字。由帧恢复的电路与解释器在 **399 次事件**上逐次相符。上升沿方案从事件 2 起确定，下降沿从事件 3 起确定；把第一份的采样沿反转后，首差就是事件 2 的未知值，而非预期的 0。

| 单项修改 | 读回的差异 | 行为 |
| --- | --- | --- |
| 区域改全局，其他条件不变 | 时钟网从 6 个具名开关增至 10 个，置一的数据位净增 15 个 | 8 对事件轨迹分别相同 |
| 上升沿改下降沿 | 8 对均只改变 `CLKINV` 一个数据位 | 只在相反的边沿采样 |
| 专用 SR 清零改置一 | 只改 `AFF.ZRST` 和 `AFF.ZINI`；表仍为 `0f0f0f0f0f0f0f0f` | 有效沿上 K17 为高时 Q 变为 1 |
| A5 清零改置一 | 真值表由 `00000f0f00000f0f` 变为 `ffff0f0fffff0f0f`，只改 32 行 | 与对应 SR 方案相同 |
| M19 换 M18 | Q 网从 5 个具名开关增至 6 个，仍从 AQ 回到 A3 | 输出位置改变，采样值不变 |

时钟与反馈部分另查了 163 对同线连接和 41 个片内连接点，包括 8 个默认接高的输入。十份重算 ECC 与命令 CRC 的错稿均被拒绝，包括将 O6 直接送往焊球、关闭 BUFHCE 使能、反向驱动 REBUF 及多开八个整列使能。另有四处错误接线或别名被检出。禁用两条时钟支路、断开反馈、指定无输出站点的 E18 时，三次实现均报 `E_IMPLEMENT`，没有生成目录。

时钟与反馈部分仍有五处公开连接缺少延时，涉及 ILOGIC 时钟出口、BUFHCE 使能、片内 CLK、AQ 和 SR。未验证时序、实板启动或电气行为。本次使用合入后的 `b8f04b7f`，与登记时的 `d1bfd340` 在器件检查和加法映射上的代码不同，不计为原冻结程序的迁移实测。

[后续冻结版重放](stage-194-frozen.md)单独构建了 `d1bfd340`。19 份交付与 `64575bfa9` 逐字节相同，399 次事件和故障首差也一致。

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
