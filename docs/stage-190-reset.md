# 异步断言与两级同步释放的物理映射

从[两字节示例](../experiments/stage190/reset/README.md)检查一个容易漏掉的行为：停钟时按下再松开复位，旧值不能在撤销后重现。把复位移到 D 端只能在时钟沿改变状态，不满足这一要求。[时钟合同](clocking.md#时钟域的边界)与原设计语法不变。

## 如何写器件描述

在 [schema 2](stage-184-description.md) 的上升沿或下降沿 `register` 模式中，可加一个 `async_reset`。例如低有效异步置一：

```toml
[modes.raw_set]
role = "register"
clock = "sample"
input = "next"
output = "state"
edge = "rising"
async_reset = {pin="force", active_high=false, value=true}
```

- `pin` 是物理控制脚名，与数据、时钟、输出脚不同。每个使用该模式的站点必须提供它的导体。逻辑脚为 `ARST`。例如[夹具](../experiments/stage190/reset/device.toml)把物理脚 `Q` 指定为复位、物理脚 `ARST` 指定为输出；拼写不参与判断。
- `active_high`、`value` 均为必填布尔值。前者定义有效电平，后者定义断言时单比特 Q 的值。复位优先于业务数据和保持。不同模式共用物理位置时，应声明排他资源和相应的配置写入。
- 归一化后，`adff_low_1` 表示低有效置一，`adff_high_0` 表示高有效清零；另外两种组合同理。无专用控制的上升沿模式为 `dff`。下降沿在同一模式键后加 `_falling`，如 `adff_low_1_falling`。schema 1 不接收异步复位或下降沿状态。映射要求逐位匹配极性与复位值，不能用普通触发器、反极性或另一个复位值顶替。

## 在映射结果中查什么

[综合](../src/fabric/synth.rs)从已展开的硬件图按根时钟域生成时序单元。直接 `async` 不引入释放寄存器，原始复位直接驱动各位。对于 `async_sync`：

1. 每个使用该控制的根域有两级释放寄存器，均按域中指定的沿采样，由原始复位异步置一。以下用上升沿举例。低有效按键要用两只 `adff_low_1`，高有效输入则用两只 `adff_high_1`。第一级 D 接常零，第二级 D 接第一级 Q。
2. 第二级 Q 驱动业务位的高有效异步控制脚。松开后的前两沿，业务位均读到有效复位；第三沿才开始工作。父子同域不重复计拍。事件桥按各自域的第二级 Q 取反产生启动指示。
3. `sync_level` 另保留两级采样，均异步清零。例如异步 RX 在工作拍 1 被第一级采入，第 2 拍后才在第二级可见；同沿读取第二级旧值的状态机要到第 3 拍才采用它。

## 验收边界

[预登记](../experiments/stage190/reset/oracle.md)与[回归](../tests/fabric_async_reset.rs)分开检查两个层次：小器件从实际交付字节恢复接线，另对 [YADAN](stage-194-eg4.md) 两份原始输入执行编译器生成的映射电路。分频灯按每组 64 个相邻状态并行检查完整转移，串口按 625 拍一个符号重放，保留父子共享、停钟、取消与恢复。运行入口为 `cargo test --locked --test fabric_async_reset`。

这些检查不提供上电初值、模拟亚稳态保证或恢复移除时序签核。真实 EG4 的站点、布线、速度角和配置位数据仍需逐项取得，不能把小器件的两字节结果当作 EG4 镜像或实板结果。

## 使能与同步复位直连

源文件仍按硬件行为写，例如上升沿同步高复位时 `next held = en ? data : held`。只有目标包知道是否存在可直接接入的控制脚。若寄存器在复位有效时无条件清零，否则使能为高才采样，可以这样声明：

```toml
[modes.capture]
role = "register"
input = "data"
output = "value"
clock = "tick"
edge = "rising"
enable = {pin="gate", active_high=true}
sync_reset = {pin="reset", active_high=true, value=false}
priority = "reset"
```

- `enable` 可单独使用。同步和异步复位只能选一种。使能和复位同时存在时必须显式声明复位优先；只有一种控制时不写 `priority`。若物理位置要求使能优先，不能声明为此模式。
- `EN` 只能替代保持本位的反馈。选择另一位或另一寄存器不是保持，不能吸收。反转条件、交换两分支都会改变所需极性。同步和异步分别用 `SRST`、`ARST`，前者在采样沿作用，后者停钟也生效。无专用脚的旧 D 端方案仍是可选候选；缺异步脚不得改走同步选择。
- `EN` 与 `SRST` 和 D 一样按实际脚声明建立与保持。异步释放单独检查恢复和移除。控制及沿写入单元种类，如 `sdff_high_0_ce_high` 和 `adff_low_1_ce_low_falling`。若两个物理位共用控制字段，对每个站点声明相同字段及实际要求；极性冲突时不能让后写覆盖前写。
- 按[独立判据](../experiments/stage190/reset/controls.md)分别验逻辑、实际模式和传输。接线和写位必须有器件依据；没有完整时序或独立芯片模型不作签核。

### 同时核对停钟、反相和关闭使能

[物理后端 53230644447](https://github.com/DreamZora/xumi/actions/runs/53230644447)（`62cb5261`）与[常规测试 53231221350](https://github.com/DreamZora/xumi/actions/runs/53231221350)（`67f4a5ef`）使用相同的实现。[控制提取](../tests/fabric_register_controls.rs)核对了保持支路、控制反相、普通数据选择器备选和声明拒绝。

[双构建 53231421948](https://github.com/DreamZora/xumi/actions/runs/53231421948)（`2f5ed41d`）从[两种实际镜像](../experiments/through197/kits/evidence/53231421948/physical/features/register_controls.json)重放输出，同时核对源级仿真。每例用一只寄存器，不另占查找表。时钟保持不动时再次复位，只有第二例立即置一。

| 采样与控制 | 镜像 | 连续 12 次观察 | 使能建立 / 保持 | 复位建立 / 保持或恢复 / 移除 |
| --- | --- | --- | --- | --- |
| 上升沿，高有效使能、同步清零 | `1f` | `001111100110` | 937 / 11 ps | 913 / 18 ps |
| 下降沿，低有效使能、异步置一 | `3f` | `110001111001` | 337 / 611 ps | 316 / 610 ps |

把同步复位建立余量压到 0 ps 仍能交付；再压 1 ps 就拒绝。使能保持与异步恢复为 −1 ps、缺使能保持或异步移除弧也拒绝。两例分别反写六个控制或通路位，最迟第三次观察就有差异。九种错误声明或接线均未交付，改用原编制包恢复。

表中时间来自[合成器件](../experiments/stage190/reset/controls/device.toml)。[EG4 对照](stage-194-eg4-registers.md)另以 40 份原生交付验证了 240 个实际控制值和相对改动，不用这张表的数值给实物器件定频。

### 两位同时保持，只有一个使能脚

在[双状态示例](../experiments/stage190/reset/mixed/README.md)中，允许更新时一位翻转，另一位采样外部输入：

```xumi
next toggle = en ? !toggle : toggle
next saved = en ? d : saved
```

两个方程各自都能使用专用使能脚，但器件只提供一个。把它留给 `saved` 后，原有的组合逻辑割可以把 `toggle` 的 D 端收成二输入异或。反过来，`saved` 的数据选择需要同时读取 en、d 和旧值，在同一张二输入表上放不下。两位的同步复位均独立接入，关闭使能也要清零。

[综合器](../src/fabric/synth/controls.rs)保留原来的控制脚方案和普通数据方案及两者顺序。按采样沿、复位行为和使能极性分组，只数能影响输出的状态位。某种使能的需求超过同型站点数时，再从展开顺序的两端分别分配，超出的位保留原反馈。若有匹配的独立同步复位脚，另试保留该脚的方案；异步复位始终接异步脚。每份输入至多增加四种控制分配，仍按原逻辑割、资源冲突、接线和时序判据筛选。这不是穷举；供给数相同的共享位置也可能互斥。

[完整分频反馈](../experiments/stage190/reset/mixed.md)另查两级异步断言同步释放和固定门竞争。手动 Actions 选 `pir` 复跑 `fabric_register_controls`、`fabric_scarce_divider` 与 `fabric_mixed_control_timing`。选 `physical-kits` 从两套程序交付的字节核对实际更新、接线故障、两角检查及撤回。

当使能来自较大的组合逻辑时，先分解选择器再搜索可能漏掉“使能、旧值”这对输入。若器件有匹配的固定真值，`-toggle` 候选会额外保留这对输入：更新分支必须恰为本位 Q 的反相，高有效用异或，低有效用同或。普通 D 和混合分配都保留原接法，专用使能的数据脚和已经合入同步复位的 D 不作此替换。即使控制脚数量充足，也可能只有普通 D 端能接回片内状态；[同沿输出副本](stage-190-output-shadow.md)仍需单独满足复位、扇出和接线条件。
