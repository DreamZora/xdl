# 33b · iCE40 位流读回与数字引脚验收

## 验收前登记

在 [阶段 11 的 HX1K TQ144](stage-11.md) 上运行 [R8](stage-r8-board.md) 的真实外设子系统。固定种子 41，以普通 XDL 给 [BoardIo](../examples/r8/BoardIo.xdl) 送地址、写数据和写脉冲，保留低有效外部复位、双时钟、异步队列、R8 的串口与队列实现。封装用双向 I/O 模型接 GPIO。系统和串口时钟由测试台分别提供 25 MHz 和 12.5 MHz。独立驱动替代固件和 AXI 总线。本项只验该配置的数字行为，不覆盖整机、电气或上板条件。

- 每次从 XDL 生成 SV，核对映射与来源。Yosys 映射到 HX，nextpnr 实际布局布线，icepack 生成位流并用 iceunpack 读回。从解包配置用 icebox_vlog 恢复逻辑，按封装脚号核验，不能从被测 PCF 反推预期连线。列出实际用到的单元、模型、状态和未测范围。缺驱动、未解析模块或黑盒不计通过。
- 分别在封装 RTL、映射器件模型、位流读回逻辑跑同一套独立引脚判据。检查复位、在途复位取消与恢复，GPIO 输入同步、驱高、驱低、释放、争用，64 拍看门狗及原因保持，状态输出，不合法写入，串口 500 kbit/s 8N1 连续发送十六进制 52 38 0a。监视多发、漏发及未知输出。
- 故意改变真实布局的引脚分配并保持测试台不动，要求定位首个错误。另做串口时长和模型覆盖的反例。只验数字功能和路由证据，不以零延迟网表推断板级时序。
- 复测入口为 `python3 -m experiments.stage33b --compiler target/release/xdl --out target/stage33b`，另用 `python3 -m unittest discover -s experiments/stage33b -t .`。工具、摘要及实际结果待测后登记。
