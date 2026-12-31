# 双探头快照：从受限命令到独立 SV 接收端

一条授权命令触发一次双探头采集。温度和电压各自成组返回，接收方只在拿到尾字节时发布本组校验值。[工程和复测命令](../experiments/stage172/system/README.md)包含两套配置、可编译的错接、修复、手写回程与生成链，以及只用 SV 和测试向量的接收工程。

**工程采用显式生成链。** 生成器核对回程的 17 个端点。与手写回程相比，两个配置各多 1 位仲裁状态，采集顶层的最长组合链同为 9 级。分组次序、首笔延迟和受阻行为在同一批输入上逐脚一致。链外的探头身份仍由[独立来源合同](../experiments/stage172/system/probes.json)检查。[分组仲裁](../stdlib/std/stream/group_arbiter.xum)使用标准根，换钟邮箱仍从工程库显式接入。

## 一次扩展和一次重构分别改变了什么

首次冻结程序为 `4ead3aebf35d6ff80fc0e5b586afe63aabea333b089865ad29c6d9b1f3c5ec3c`，原试用库结果可在 `de0d78c8` 重放。本轮以 `bb43ba19` 的 `xdl 0.1.0-alpha` 和 `761a26fb` 收录的仲裁器重跑同一组输入。第一次验证时，先登记[整机判据](../experiments/stage172/system/plan.md)（`263b2b38`）和[接收端判据](../experiments/stage172/system/receiver/plan.md)（`502f1caf`）。两次修改均保留采集顶层、两个实例名和下游输入接口。

| 工程修订 | 变化 | 采集顶层声明状态 | 采集 SV 综合 FF / 组合单元 / 深度，red · blue |
| --- | --- | ---: | --- |
| `b64e75d0` | [原版](../experiments/stage172/system/original/burst.xum)只保留读数低字节，手写两路仲裁 | 84 位 | 76 / 122 / 10 · 76 / 123 / 10 |
| `c15da643` | 只改[一个共享模块](../experiments/stage172/system/burst.xum)，两个实例都保存 16 位读数，低字节后再交高字节 | 100 位 | 92 / 139 / 9 · 92 / 140 / 9 |
| `20e5ad88` | 用[回程合同](../experiments/stage172/system/replies.json)替换[手写仲裁与邮箱接线](../experiments/stage172/system/hand/replies.xum)，原试用组件 | 101 位 | 93 / 159 / 12 · 93 / 160 / 12 |
| `09ecfb9c` | 回程改用 `std.stream.group_arbiter`，两套配置的事务记录不变 | 101 位 | 93 / 149 / 9 · 93 / 150 / 9 |

扩展增加两个高字节寄存器。手写仲裁用两位记录优先路和锁定，标准库分组仲裁用两位独热游标和一位锁定。两种实现都用 7 位请求箱和 9 位回程箱，各用两条两级单比特同步链。表中声明状态含存储和同步链；综合按 Yosys 0.52 展平且不运行 ABC 的单比特网表计算。

## 哪一沿才算执行

[red](../experiments/stage172/system/red.toml) 只允许主机 1 访问 0x54，[blue](../experiments/stage172/system/blue.toml) 只允许主机 0 访问 0xa4。主机身份来自可信上游。命令只带 7 位标签穿过请求箱，错主机和非目标地址在主侧直接拒绝，不能触发采集。

同相无阻塞时，标签 61 在 t=1 被接收。到 t=5 的采集沿，温度为 `0xaf10`、电压为 `0x70c9`。t=6 才开始向回程邮箱投递。扩展版依次在 t=10、17、24、31、38、45 交付两组 `3d 10 af` 和 `bd c9 70`。原版在 t=17、31 完成两组；扩展版改为 t=24、45，首项延迟仍是 9 拍，每项间隔 7 拍。red 对扩展版两组分别给出 `fc`、`f6`，blue 给出 `82`、`04`。

[独立日历](../experiments/stage172/system/oracle.py)另测 2:5、5:2 周期比和两侧停钟。按[实际引脚](../experiments/stage172/system/vectors.py)复原的扩展版与重构版记录相同：

| 配置 | 标签 17：接受 / 采集 / 两个组尾交付时刻 | 请求 / 组头 / 中间项 / 尾项受阻沿数 | 复位后标签 13 的两个组尾 |
| --- | --- | --- | --- |
| red | 66 / 115 / 204、272 | 87 / 2 / 22 / 10 | 872、932 |
| blue | 75 / 106 / 230、330 | 38 / 2 / 10 / 10 | 880、955 |

每档拒绝 4 条，授权投递 7 条，实际采集 6 次，完整交付 10 组，另交付 1 个组头。t=710 双域同步复位时，标签 11 尚未执行；t=800 再复位时，标签 12 已经采集，只有温度组头交付。复位丢弃剩余 5 字节和校验器中间值，不重放。此处由测试台观察探头端才能区分两次复位；主机未收到回包时不能凭此自行推断对端是否执行。

## 错接怎样暴露，怎样恢复

[错误补丁](../experiments/stage172/system/swapped.patch)只交换两个 16 位输入，编译成功，通用综合的触发器和组合单元数与修复版相同。来源合同给出 `sampler.heat.reading` 应接 `sampler.temp`、实际接 `sampler.volts`。不看合同，第 34 事件（t=16 沿后）已经能看到首差：组头仍对，温度低字节应为 16，实际为 201；下一上升沿才会接收这个错字节。恢复[正确模板](../experiments/stage172/system/sampler.xum.in)并重新展开，两档的来源合同和完整轨迹均通过。

[独立接收工程](../experiments/stage172/system/receiver/README.md)（`0b0c1a43`）把 `take` 错接为 `active` 时，受阻尾项在第 6 沿提前发布。修复后第 7 沿才发布。另用整数 2 覆盖布尔参数，原生拒绝，Icarus 和 Yosys 均定位到 `XUMI_INVALID_PARAMETER_L1_C15`。

## 固定交付和下游改参

[联合复验](../experiments/stage172/system/__main__.py)（最初提交 `b8520f63`）用同一源码修订的普通版和静态 ORC 版分别在无仓库、无 Python 环境生成和仿真。两个引擎对原版 red、blue 分别检查 835、939 个事件，对扩展、重构分别检查 979、1,119 个事件。每条日历第一行只设置初始电平。采集顶层与校验子模块各自复验 V、SV、两级 RTLIL 的综合前后行为；RTLIL 先由 Yosys 直接读取再转 Verilog 回放。

[整机顶层](../experiments/stage172/system/station.sv)在没有 Xumi、Python 和仓库的下游，用同一份 `receiver.sv` 切换两份固定版和一份带布尔实参的 `digest`。后者在接收端按 red 用加法、blue 用异或。两种交付均用[同一测试台](../experiments/stage172/system/station_tb.sv)核对综合前后每个已定义的沿前、沿后观察点。接入正式组件的整机 red、blue 各用 110 位触发器，组合单元从 201、170 分别降至 191、160，最长逻辑链从 12 级分别降至 11、9 级。两种交付在同一配置上的这些数字一致。

[完整记录](../experiments/stage172/system/results.json)中 `ledger` 的 `repaired` 同时用于通过逐笔比较的生成链；`hardware` 每档的 `fixed` 和 `parametric` 包含下游，其他四列仅计采集顶层。八份整机的 HX8K 三种子布线和位流回放见[实际物理结果](stage-172-physical.md#独立整机从采样命令到下游分组校验)。数字事件不能验证亚稳态、板级 I/O 窗口或保持裕量。
