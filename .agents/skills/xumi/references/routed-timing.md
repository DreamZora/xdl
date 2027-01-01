# 布线后怎样查时序

`xumi implement` 需要[器件与引脚文件](implement.md)。设计里的 `timing` 或 `--timing board.xumt` 给出逻辑时钟和 I/O 到达窗口。例如：

```xumi
timing {
    clock clk = 100MHz
    input d relative rising(clk) min 50ps max 100ps
    output q relative falling(clk) min -25ps max 100ps
}
```

若寄存器在上升沿发射，检查输出建立时只有 5000 ps。先在 `report.json` 查 `timing_analysis.scenarios.status`。没有该项时只有旧的理想参考估计，不能据此确认保持和偏斜。

- `violated`：在 `corners.<角名>.checks` 找负的 `slack_ps`。核对发射/捕获沿、接收脚、时钟到达和路径中的单元与开关。改线后必须重新实现。
- `incomplete`：按 `missing` 补约束或该器件、该模式、该角的时延；不要把缺项改成零或切掉路径。路径全是常量才可能为 `not_applicable`。
- `met` 只表示所给模型下的检查达标。另行解码镜像并回放实际电路；`signoff=not_verified` 不是板级签核。

如果器件只给出一侧传播延迟，在 `device.toml` 对应角的 `switches`、`comb`、`tcq` 或条件弧 `delay_ps` 写 `{max=17}` 或 `{min=6}`，单位 ps。完整数据写 `[6,17]`；不要写 `[17]`。用 `xumi device inspect DIR --switch entry` 查原值。把[示例](../../../../experiments/stage189/sample/device.toml)慢角的 `entry` 改成 `{max=17}`，不选档时输入建立仍余 9869 ps，输入保持未知；显式选档时没有其他合格方案，应拒绝。补回完整数据后十二项应全部恢复。

若器件声明 PLL，板级 `pins.json` 的 `clock_plan.references_hz` 按物理脚给参考频率，例如 `{"1":100000000}`。逻辑主钟仍写设计要求的频率。出现 VCO、反馈、时钟轨或 bank 错误时，先核对真实接线、允许的输出模式和接收区域。参考钟中断后，即使锁定位保持，也不能继续认定时钟有效。

动态切换参考时，备用脚既要在板级 `clock_plan.references_hz` 中给频率，也要有器件侧的物理连接。查 `scenarios.network.controllers.<控制器>.inputs.<脚号>` 的 `site`、`terminal`、`switches`；例如 `site="auxiliary"` 经 `switches=["backup"]` 到独立输入 `terminal="mux_b"`。确认站点与开关已由同一镜像使能。空闲脚不代表接得通。用报告中相应的 `sources.<脚号>.connection` 查路径，`network.occupied` 查两路合占，核对切换后最差裕量。

存储的读写脚即使同源也要各查时钟插入延迟。反沿写入要查写时钟的下降沿，不能套读口的上升沿或整周期预算。

异步复位的释放窗口放在 `clock_plan.releases`，如 `{"rst":{"clock":"clk","rising":true,"min_ps":10,"max_ps":30}}`。查实际异步脚的 `recovery` 和 `removal`；同步复位的 `timing reset` 不代替这两项。

备用源也会占用实际资源。用 `device inspect --report` 查 `selection.peak_basis` 和首选的 `channels.used`，并核对原报告 `timing_analysis.scenarios.network.occupied` 的主备联合用量。已计入的共享通路不要再加一次。
