# 把源码或下游 SV 送到 HX8K 引脚

从仓库根运行，指定解包后的编译器和不存在的输出目录。Linux、Python 3.11+、bubblewrap、Icarus 12、Yosys 0.52、nextpnr-ice40 0.9 和 IceStorm 的 `icepack`、`iceunpack`、`icebox_vlog`。若 iCE40 的数据库和原始数字模型不在系统位置，用 `XUMI_ICE_ROOT` 指定含 `share/{nextpnr,yosys}` 的安装根。Python 只做试验编排和独立判定。

```sh
python3 -B -m experiments.through172.physical "$x" "$out/device" --jobs 4
```

- 加 `--only hand two three remote` 可只重建[原双窗、模板双窗、受限三窗和独立时钟三窗](fabric.py)。独立预期按总线握手、目标执行、响应回执复核；三窗包括拒绝写入和读清，换钟包括两种时钟比例、停钟、背压和三种复位时机。
- [五路帧、写回和匹配器](packet.py)的手写、逐项和成组版本分别运行。逐项次序不同，不用逐项预期验证整组。匹配器另取[独立修改](../../stage168/hold/answers/)的首套取消实现。多段[仲裁链和响应链](chain.py)由实际工程调用；生成源码必须和当前程序的结果相符。用 `--only path_hand path_generated` 单独测 33 位回执链的满速输入和阻塞 20 拍后的排空，确保单笔在途的整机没有掩盖少一个槽的问题。
- [独立接收端](ip.py)只把 `export` 包的设计文件放进硬件，不附加监测器。固定版和参数化版使用相同输入和引脚；两种位宽的采样历史只在下游改变 SV 实参。
- [双探头整机](station.py)将请求、跨域采集、整组回程和外部 SV 接收端连在一起。分别给 `red`、`blue` 添加 `_original`、`_extended`、`_fixed` 或 `_param` 后缀选档。后两档只改下游校验模块的交付方式；两种配置的参数化设计文件必须相同。
- [固定插座](fixture.py)使用 CT256 的同一组引脚。同一对照核对相同的 PCF 和实际输入。超过 96 脚的设计用 `load` 单独写入 32 位输入页，组合读出每一个输出页。装载时不翻转 DUT 时钟；已存值不变的页不必重写。以连线顺序确定页号，追加端口不移动已有页位。未复位的未知位不与器件上电值比较。
- [器件台架](device.py)先比对带夹具的映射模型，再分别检查三个种子的布线网表和反解位流。原语库存按编译后 VVP 实际实例枚举。反解不改动 Verilog，用 Yosys `check -assert` 和 `scc -expect 0` 核对驱动与环路；IceStorm 的 `-D` 会把其正常输出的进位线误报为未驱动。
- [端点检查](coverage.py)按放置结果核对有源 LC 寄存器引脚、SDF 的正负沿记录、寄存器输出弧与跨域同步级。恒定输入按实际驱动 LUT、互连和两极性约束核对，单列为 `constant_inputs`。详细路径和零保持记录不意味着有保持裕量或 I/O 与跨域签核。

[三个反例](faults.py)只作用于种子 1 的副本：在五路帧的反解网表删掉一根真实进位驱动，另在接收侧互换授权位 0、4 的封装脚；在三窗独立域报告中删掉使能下降沿的检查弧。必须分别报出具体网名、首次错误和缺失弧。

每项有 `socket.v`、`bench.v`、`drive.txt` 和 `result.json`。在种子目录查看 `pins.bin`、`decoded.v`、`placed.trace`、`decoded.trace`、`timing.json` 和 `timing.sdf`。总表 `report.json` 区分 `bare` 原电路映射、`mapped` 夹具映射和 `routes` 逐种子布线。缺少要求的弧、行为错误、超出资源或同域建立预算均不能通过。见[预登记判据](plan.md)、[40 个配置](results.json)和[结果解读](../../../docs/stage-172-physical.md)。

## 只复验分组仲裁变更

`761a26fb` 将组仲裁加入正式库。`packet.py` 在临时目录把原题导入换成 `import std.stream as packet`，不修改封存稿。帧流和双探头直接使用正式组件。复验本次改变与配对对照的 22 个配置：

```sh
python3 -B -m experiments.through172.physical "$x" "$out/group" --jobs 4 --only \
    frame_plain frame_group writeback_plain writeback_group scanner_plain scanner_group \
    cancel_plain cancel_group direct_hand direct_generated cut_hand cut_generated \
    lanes_hand lanes_generated cross_hand cross_generated red_extended red_fixed red_param \
    blue_extended blue_fixed blue_param
```

按 `runs` 中的完整名字和[总表](results.json)逐项比对；其余路径的输入与复测修订见[报告](../../../docs/stage-172-physical.md)。单独对比优化前、只改控制与最终两种库根用[第 168 阶段复测](../../stage168/README.md#复查面积和关键路径)。
