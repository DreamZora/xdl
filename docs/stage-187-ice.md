# 第 187 阶段：HX8K 的表内寄存与进位出口

[公开电路](../experiments/stage187/ice/flags.xum)同时输出四路寄存标志和两位加法的组合进位。
若在每个寄存位置的 LUT 里只接一根直通线，四个标志还各需一个组合位置。若给它们使用原位的表，
就有机会省下四处。进位单独核算：普通 LUT4 能直接求出这个四输入函数，
两级硬件进位还要经过第三个位置才能接入普通互连。**本题减少位置的来源是表与寄存器合并；
进位专线和出口反而多占两处。** 实际净差以每份镜像解码后的占用为准。

## 什么时候可以合并

[映射](../src/fabric/synth/registered.rs)针对 schema 2 的 `registered_table` 生成附加候选。
输入为 `CLK` 和实际使用的 `I0`、`I1` 等，输出只有 `Q`，在上升沿采样。
如果组合结果还驱动别处，就不能删去那根组合网。
按有效输入数匹配有余量的表，高地址位重复函数，换脚与真值置换同步。
原方案保留；是否合法还需检查同一位置、共享时钟、引脚可达与配置位。
下述 HX8K 实测修订先覆盖分离表与 FF，再合并。现行[直接匹配](stage-187-logic.md#具名表树和表内寄存)也能在缺少独立表或 FF 时选择寄存表，两种算法均不跨时钟沿移动状态。

[实验包](../experiments/stage187/ice/pack.py)修订 `icestorm-20250207-lc-1`。
使用 HX8K-CT256 的完整线网和原始有向开关。每个逻辑位置给出组合表、直通寄存、
表内寄存三种互斥选择。寄存选择共用块时钟线与极性。另在每个逻辑块从位置 0 开始，
提供两、三、四级短链，初始进位可为 0 或 1。每级的两个操作数相邻排列，低位对在前；
各级计算三个输入的多数值，最后一级的 COUT 接到下一位置的 I3，
在该位置写入直通 I3 的真值并旁路寄存器。整组占用全部用到的位置。
链的行为写成固定真值；没有按加法语法、信号名或器件型号分派。
本包只提供逻辑和 I/O，不含块 RAM，亦未提供跨块或中间抽头。
[第 175 阶段](stage-175.md)的数据与旧命令仍可直接使用。

## 读回与时序边界

按[预登记与复跑命令](../experiments/stage187/ice/README.md)分别生产和读回。
IceStorm 从原生镜像恢复线网，Icarus 回放输入；另查每个 LC 的配置位，
核对表依赖哪些地址位、FF 使能与极性、进位起点、级数和出口。
交付网表和站点索引只用于之后的交叉核对。
[时序表](https://github.com/YosysHQ/icestorm/blob/7fbf8c0/icefuzz/timings_hx8k.txt#L45-L85)
对表内寄存按各输入到上升沿的建立时间直接计费，不再加一次组合表延迟。
链的估计逐段计入操作数到进位、后续进位级、出口
[输入选择器](https://github.com/YosysHQ/nextpnr/blob/9715a1d56580d0652b4a90d58eb4096ba537e3ce/ice40/chipdb.py#L421-L425)
和 I3 到输出。缺少完整早晚角和外部路径约束，本例使用默认映射，
不能据此判定九档取舍或签核频率。无板卡条件下，烧写、上电和电气行为均为 `not_run`。

## HX8K 实测：三个种子均由 9 处降到 7 处

[Actions 53170745986 的 iCE40 作业](https://github.com/DreamZora/xumi/actions/runs/53170745986/job/164652071686)
在修订 `78e594f105837a91ac458e6222c825e89c83bf636df7b00cb804d03f6b3dc937` 上通过。
用[同一组引脚与 25 MHz 约束](../experiments/stage187/ice/README.md)比较
`icestorm-20250207-xumi-2` 和 `icestorm-20250207-lc-1`。
[独立读回](../experiments/stage187/ice/evidence/53170745986/summary.json)覆盖六份原生镜像。
每份 16 行，逐行核对上升沿后、高电平改变输入后、下降沿后的输出，共 48 次。

| 种子 | 逻辑位置（原包 → 新包） | 报告中的路由开关（原包 → 新包） | 进位所在块 |
| --- | --- | --- | --- |
| 1 | 9 → 7 | [88](../experiments/stage187/ice/evidence/53170745986/1/separate/report.json) → [77](../experiments/stage187/ice/evidence/53170745986/1/packed/report.json) | X10Y30 |
| 7 | 9 → 7 | [88](../experiments/stage187/ice/evidence/53170745986/7/separate/report.json) → [80](../experiments/stage187/ice/evidence/53170745986/7/packed/report.json) | X10Y32 |
| 41 | 9 → 7 | [83](../experiments/stage187/ice/evidence/53170745986/41/separate/report.json) → [77](../experiments/stage187/ice/evidence/53170745986/41/packed/report.json) | X10Y31 |

以种子 41 为例，[原包回读](../experiments/stage187/ice/evidence/53170745986/41/separate/chip.v)
的四个 FF 前都是 I0 直通；[新包回读](../experiments/stage187/ice/evidence/53170745986/41/packed/chip.v)
的四个 FF 分别采样两输入函数。X10Y31 的 0、1 号位置计算进位，
2 号位置经 I3 导出到 D2。三次都选中 `compact-registered`，净省 2 处（22.2%）。
开关列只计逻辑网络的路由，进位出口选择器已计入站点配置。每份镜像均为 135,096 字节。

种子 41 的[异或改或](../experiments/stage187/ice/evidence/53170745986/bad-function/reference/trace.log)
在第 3 行正沿得到 `1101`，期望 `1100`。
[修改解包副本的初始进位](../experiments/stage187/ice/evidence/53170745986/bad-carry/trace.log)
在第 0 行高电平把输入改为 5 后得到 1，期望 0。
错误封装 `tq144` 被拒绝，恢复后镜像逐字节一致且[重新通过 48 次观测](../experiments/stage187/ice/evidence/53170745986/restored/reference/trace.log)。

两包均缺时钟引脚的一条弧，影响四条时钟路径。新包分别检查两个数据输入的建立时间，
输入路径由 4 条增至 8 条；没有外部约束的路径总数由 9 条增至 13 条。
本轮只验证初始进位为 0 的两级链；同一轮的 GateMate 作业失败，须独立判定。
