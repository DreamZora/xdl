# HX1K-TQ144 数字 RAM 回归

复测需要本地 Git 历史。独立输入、工具身份和两份发行程序共用的观测判据来自 `286225ab`。实际综合、布局和回放仍使用传入的程序及本地工具，输出写入新目录。

选择已实测的 [HX1K](../../docs/stage-52ram.md) 做块 RAM 的主验。使用发行程序，不启用试验转发。使用 Yosys 原始 `cells_sim.v` 和 Icarus [Verilog-2005 模式](../../docs/stage-53io.md)观察布线后的输出脚。从复位首拍核对外部已知位，不预热、不修改模型、不用内部信号代替封装脚。全部物理任务留在测试与器件包层。

- [512×16 独立读写口](../stage39b/Manual.xum)使用两块物理 RAM、16 位逐位写掩码、显式旁路、镜像和一级延迟观察。核对 [52R](../stage52ram/) 的逐位独立数组预期、原始冷启动、物理 INIT、每根 MASK 脚与使能、缺 RAM 模型、错接、错初值和恢复。
- [双时钟采集](../stage64ram/BufferedMeter.xum)使用可停钟的发送队列、跨域通知、接收域历史存储和读旧值语义。独立比对解释器、映射后、布线后与位流恢复的全部外部输出，以及硬块内部每个实际读写事件。映射和布线按未初始化数组推导原始读值。位流按实际解出的 INIT 推导，单列原始读口差异。检查丢写、重复写和复位时非法接受，最后再用正确设计重跑。
- 从空目录重新综合、布局、打包、解包并重打包，核对单元、实际执行的模型、封装脚和全部轨迹。缺模型、错脚、错误轨迹、少事件、旧程序冒用均不得作为通过。只对所用配置给出数字行为结论，不把时序估计、实物行为或其他器件模型纳入。

按[已有工具清单](../stage52ram/README.md)配置 `XUMI_ICE_ROOT` 和 PATH，在仓库根执行。需 Python 3.11+、Yosys 0.52、Icarus 12、nextpnr-ice40、IceStorm 和 bubblewrap。只使用受信任的包和工具。`--compare` 对照归档，允许调用方显式指定的程序身份更新，其他结果须一致。输出目录须尚未存在。

```sh
python3 -m experiments.verified_ram --compiler /path/to/xumi --out target/verified-ram --compare
python3 -m unittest discover -s experiments/verified_ram -t .
```
