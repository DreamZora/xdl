# EG4 串口监视器：输出末段和输入垫

`yadan_monitor/timing-23` 的 P52 有三条非时钟接收支路。Xumi 分别从数据、使能和复位的最后一段导体接到垫内入口，并在 P34、P50 和 P54 观察三个输入根。用[六路独立信号](../experiments/stage197/tdroutes/serial/pads/boundary.xum)实际交付，**5 处选路和 4 个垫的 58 个位置全部符合 TD**，其中 28 个一、30 个显式零。该局部图不含上游逻辑、时钟树和完整串口行为，接到[整图](stage-194-eg4-serial-routes.md)后不能把这 58 位重复计数。

| 区间 | 位置数 | 证据 |
| --- | ---: | --- |
| P52 的 D、CE、RST 最后一步 | 4、3、5 | [同址撤单线、换来源](../experiments/stage197/tdroutes/serial/pads/evidence/36127d138/switches.json) |
| CE、RST 的局部前驱 | 4、4 | [同根平行边与不同根](../experiments/stage197/tdroutes/serial/pads/evidence/36127d138/codebook.json) |
| P52 输出设置 | 22 | [寄存器和电气单改](../experiments/stage197/tdroutes/serial/pads/evidence/36127d138/settings.json)，另比 P51 和 P52 |
| P34 时钟、P50 按键、P54 接收 | 5、5、6 | [输入设置、移网再移脚](../experiments/stage197/tdroutes/serial/pads/evidence/36127d138/combined.json) |

## 两条同起点、同终点的边不能按一条处理

在 `default-15` 的 CE 和 `timing-6` 的 RST 上，去掉 PIP 后均清零两位。改为同一导体的边界折返，则一位清零，另一位置一。这解释了为什么按导体名消重会产生错误的物理选择。原生图保留[七条实测候选边](../experiments/stage197/tdroutes/serial/pads/evidence/36127d138/package.json)，用工程禁用项分别选择正常、单独折返和同时折返。对照只认实测接法，不猜两条入边在图文件中的顺序。

[实际读回](../experiments/stage197/tdroutes/serial/pads/evidence/36127d138/report.json)的 1,259 帧均通过格式和校验检查；默认选择的 58 个受测位置无偏差。单独折返各变 2 位，同时折返变 4 位，位置均与独立对照相同。使能的两个候选都断开后报 `E_IMPLEMENT`，不产生交付。恢复后原生镜像逐字节一致。错误前驱、[反相开关](../experiments/stage197/tdroutes/serial/pads/evidence/98fa7545d/report.json)、漏记显式零位、重算帧校验后分别损坏 5 处选择和 4 个站点全部被检出。

## 怎样区分路线和站点

同一接收垫移除 RX 网，在两份原件中分别清除或改变 14 和 12 位；此时才移去 P54 实例和约束，两份都只再清除相同的两位。P52 则另测常高、常低、组合直通和三态输出，在 P51 与 P52 间换脚。常高没有路由，P52 特有的 7 个一在另外三组全部重现，其中 5 个已由单改定位，余 2 个只按共同响应处理。

输出状态、驱动、旁路控制、RX 输入和混合五种改动分别改变 5、9、4、4 和 17 位，与单项预期差集完全一致。测试范围只交付默认 LVCMOS33、驱动 8 的受测接法；驱动 2 和 12 在这份 PNL 上响应相同，不能推断为独立编码或电气行为相同。

2027-01-02 UTC，本机断网使用 TD 2026.2_SP1 和 [Actions 程序 `b8f04b7f`](https://github.com/DreamZora/xumi/actions/runs/53313691404)。[复跑入口](../experiments/stage197/tdroutes/serial/pads/README.md)中，选择表 `46897bf2c`，站点 `c079dc1fd`，制包和原生交付 `a187d63e9`。首次核验漏挂对照布局而停止；核验器 `36127d138` 补齐只读布局并核对每一项显式写入，沿用同一原生交付。`98fa7545d` 增加实交开关反相负例。目标传输只在核验时读取。目标布局曾用于前期研究，不计盲测。未做时序签核或实板验证。
