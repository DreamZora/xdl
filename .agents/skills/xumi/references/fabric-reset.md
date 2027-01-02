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
