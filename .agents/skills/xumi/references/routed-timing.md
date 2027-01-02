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

当[寄存器到输出焊盘的整段测量](../../../../docs/stage-189-egress.md)已算在时钟到 Q 的延迟中，在相应角按实际模式名声明，例如：

```toml
[scenarios.corners.slow.cells]
store.tcq.state = [5, 25]
transmit.comb.sense.PAD = {included_in_tcq = "store"}
```

仅适用于该模式 Q 与焊盘输入同一导体、不经开关的连接。核对输出 `path.arcs`：建立用 25 ps，保持用 5 ps，垫弧的 `included_in_tcq` 应指向同一发射脚。没有测量依据不能这样写，也不能用 `[0,0]` 替代。外部输出窗口仍由工程提供。

若器件声明 PLL，板级 `pins.json` 的 `clock_plan.references_hz` 按物理脚给参考频率，例如 `{"1":100000000}`。逻辑主钟仍写设计要求的频率。出现 VCO、反馈、时钟轨或 bank 错误时，先核对真实接线、允许的输出模式和接收区域。参考钟中断后，即使锁定位保持，也不能继续认定时钟有效。

有共用后分频时，在器件的 `pll` 中写 `post_divider={divide=2,divide_range=[1,4],max_hz=4000000000}`，另有下限可加 `min_hz`。按[实际反馈位置](../../../../docs/stage-189.md#相同的输出频率不同的内部频率)选回路：`"post_divider"` 取共用分频之后；`{counter="tree"}` 还计入已用输出 tree 的分频值；`{tap="tree"}` 只要求接通，不乘输出除数。查 `network.controllers.<名>.sources.<脚>` 的 `vco_hz`、`post_hz`，再看输出。两级内部频率任一越界都不能交付。[合成器件例](../../../../experiments/stage189/post-divider.toml)的 100 MHz 输出不变，后分频由 2 改成 1 就会让 VCO 从 4 GHz 降到非法的 2 GHz。

动态切换参考时，备用脚既要在板级 `clock_plan.references_hz` 中给频率，也要有器件侧的物理连接。查 `scenarios.network.controllers.<控制器>.inputs.<脚号>` 的 `site`、`terminal`、`switches`；例如 `site="auxiliary"` 经 `switches=["backup"]` 到独立输入 `terminal="mux_b"`。确认站点与开关已由同一镜像使能。空闲脚不代表接得通。用报告中相应的 `sources.<脚号>.connection` 查路径，`network.occupied` 查两路合占，核对切换后最差裕量。

存储的读写脚即使同源也要各查时钟插入延迟。反沿写入要查写时钟的下降沿，不能套读口的上升沿或整周期预算。

异步复位的释放窗口放在 `clock_plan.releases`，如 `{"rst":{"clock":"clk","rising":true,"min_ps":10,"max_ps":30}}`。查实际异步脚的 `recovery` 和 `removal`；同步复位的 `timing reset` 不代替这两项。

备用源也会占用实际资源。用 `device inspect --report` 查 `selection.peak_basis` 和首选的 `channels.used`，并核对原报告 `timing_analysis.scenarios.network.occupied` 的主备联合用量。已计入的共享通路不要再加一次。
