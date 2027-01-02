# 在器件上保持异步复位

上升沿域中，直接异步复位 `reset async low(rst_n)` 断言立即生效，松开后首沿采样。要两级同步释放，写：

```xumi
module toggle(in clk: clock, in rst_n: reset, in en: bit @sys, out q: bit @sys) {
    domain sys = rising(clk) reset async_sync low(rst_n)
    sync sys {
        reg stored: bit = 0
        next stored = en ^ stored
        drive q = stored
    }
}
```

先断言一次建立初态。时钟停高、`en=0` 时再按键也要立即清零；松开并令 `en=1`，前三个上升沿后的 `q` 应为 0、0、1。复位值不保证上电状态。

`xumi implement toggle.xum --device-data part --pins pins.json --out out` 需要 schema 2。器件作者在 `device.toml` 声明实际控制脚，例如：

```toml
[modes.raw_set]
role = "register"
clock = "sample"
input = "next"
output = "state"
edge = "rising"
async_reset = {pin="force", active_high=false, value=true}
```

`pin` 是物理脚名，`active_high` 与 `value` 分别是有效电平、断言时的单比特值，均须显式填写。此例的两只释放寄存器低有效置一，业务寄存器另需高有效清零。若缺 `adff_low_1`，核对器件有没有两只这样的可用寄存器及对应接线；不能用 D 端选择器代替异步脚。

在 `circuit.json` 检查原始复位接两级的 `ARST`，第一级 D 接常零、第二级 D 接第一级 Q，业务位的 `ARST` 接第二级 Q。父子同域共享一对，不同域各自释放。另查实际路径的恢复和移除时间；生成镜像不代表时序通过。

若设计采下降沿，写 `domain sys = falling(clk) reset async_sync low(rst_n)`，把器件包中相应的释放与业务模式都声明为 `edge="falling"`。两次上升沿不能推进释放，松开后 `en=1` 时前三个下降沿的预期为 0、0、1。查 `adff_low_1_falling` 与 `adff_high_0_falling`；缺少模式时补具名描述和真实配置依据，不在时钟线上临时插反相器。见[按沿检查](../../../../docs/stage-189.md#按实际采样沿验收物理模式)。

## 把保持分支交给使能脚

同步复位时照常写 `next held = en ? data : held`。要用硬件使能脚和同步清零，按[完整模式](../../../../docs/stage-190-reset.md#使能与同步复位直连)在 `role="register"` 里加入：

```toml
enable = {pin="gate", active_high=true}
sync_reset = {pin="reset", active_high=true, value=false}
priority = "reset"
```

检查 `circuit.json`：`sdff_high_0_ce_high` 的 `EN` 接 en，`SRST` 接原始高有效复位，D 直接接 data。使能关闭、复位有效时下一拍仍必须清零。写 `en ? held : data` 需要低有效使能；把 held 换成另一状态位不能用使能脚替代。异步置位用 `async_reset` 替换 `sync_reset`，不能同时声明。用实际计时报告区分建立保持与恢复移除。

两个状态共用 `en` 但只有一处带使能脚，仍可分别写 `next toggle = en ? !toggle : toggle` 和 `next saved = en ? d : saved`。在[双状态示例](../../../../experiments/stage190/reset/mixed/README.md)目录运行：

```sh
xumi implement mixed.xum --device-data . --pins pins.json --seed 1 --opt area-3 --out small
xumi implement mixed.xum --device-data . --pins pins.json --seed 1 --opt timing-3 --out fast
```

预期镜像分别是 `d6`、`e6`。查 `mapping` 中的 `mixed-first` 或 `mixed-last`：`toggle` 的 D 由异或表反馈，`saved.EN` 接原使能，两者的同步复位都必须有效。专用脚不足时只试从两端优先分配，不保证穷举所有组合。

## 输出寄存器与片内反馈同拍

在[单状态翻转器](../../../../docs/stage-190-output-shadow.md)中，仍写 `next stored = en ^ stored` 和 `drive q = stored`。从仓库根运行：

```sh
d=experiments/stage190/reset/output_shadow
xumi implement "$d/../toggle.xum" --device-data "$d" --pins "$d/pins.json" --seed 1 --out shadow
```

预期镜像 `06`。若 `mapping` 含 `-output-shadow`，核对 `stored$output_shadow` 与 `stored` 共用有效沿及同一条同步释放链，前者使能时采样后者旧值的反相。它多占一个寄存器和反相器，不加一拍延迟。只适用于复位先断言、单比特反馈且同一焊盘只有一个输出站点且导体由专用触发器独占的接法。

若 `mapping` 含 `-toggle`，说明该状态在使能时取本位反相，另一分支保持本位。高有效使能可用异或，低有效可用同或。若更新来自另一状态，不能这样替换；去查 `circuit.json` 的两个实际输入。
