# SpinalHDL 的时钟域、跨域协议与仿真复用

本文结合 SpinalHDL v1.15.0 源码、官方手册和历史修复做静态分析，未运行上游工具。Xumi 可以借鉴其中的三项做法，让工具标明更新状态的边沿、追踪跨域协议，并区分可复用的仿真模型与每次运行的独立状态。

## 时钟关系和寄存器行为分开记录

在 [ClockingArea](https://spinalhdl.github.io/SpinalDoc-RTD/master/SpinalHDL/Structuring/clock_domain.html#introduction) 内创建寄存器时就绑定了当前域。将赋值语句挪进另一个域不会迁移寄存器。编译器的 [areSynchronous](https://github.com/SpinalHDL/SpinalHDL/blob/v1.15.0/core/src/main/scala/spinal/core/ClockDomain.scala#L297-L303) 在两域共用一根时钟线时直接返回真。这个判定服务于跨域检查。即便检查通过，正负沿之间能留给组合逻辑的时间、两个复位源能否独立释放，都要另行分析。

[普通时钟使能的优先级](https://spinalhdl.github.io/SpinalDoc-RTD/master/SpinalHDL/Structuring/clock_domain.html#signal-priorities-in-hdl-generation)从高到低为异步复位、时钟使能（CE）、同步复位、软复位。父域 CE 关闭时，同步复位可能被屏蔽。[慢速域生成器](https://github.com/SpinalHDL/SpinalHDL/blob/v1.15.0/core/src/main/scala/spinal/core/ClockDomain.scala#L447-L469)保留父时钟，给寄存器加周期性使能。有同步复位引脚时，按有效电平归一化后，其使能相当于 `(上一拍的 tick 或 复位) 且 父 CE`。这能越过分频等待，仍受父 CE 限制。

[复位同步器](https://github.com/SpinalHDL/SpinalHDL/blob/v1.15.0/lib/src/main/scala/spinal/lib/CrossClock.scala#L243-L278)复制目的域、改用外部异步复位，并通过寄存器链移入释放电平。复制域时会继承 CE。若 CE 要等复位释放才生效，就有互相等待的风险。Xumi 可按[时钟契约](../clocking.md)将业务使能放在状态更新条件内，复位同步器直接使用目的时钟，另行表达真正的停钟。

## 从跨域路径追到具体协议

[跨域检查器](https://github.com/SpinalHDL/SpinalHDL/blob/v1.15.0/core/src/main/scala/spinal/core/internals/Phase.scala#L1972-L2085)沿赋值表达式和外层条件回溯，报告源、目的、时钟和连接路径。遇到 `crossClockDomain` 标签会停止追踪。标签本身不产生同步电路。Xumi 应让诊断指向跨域原语和它承担的协议，避免用一个通用标签消除告警。

| 传输目标 | 上游实现及适用条件 |
| --- | --- |
| 稳定电平 | [BufferCC](https://github.com/SpinalHDL/SpinalHDL/blob/v1.15.0/lib/src/main/scala/spinal/lib/CrossClock.scala#L39-L91) 实例化寄存器链。级数依次取显式实参、域标签、时钟线标签或默认值。仅按调用点参数缓存展开结果会遗漏上下文。 |
| 独立事件 | [PulseCCByToggle](https://github.com/SpinalHDL/SpinalHDL/blob/v1.15.0/lib/src/main/scala/spinal/lib/CrossClock.scala#L223-L240) 在源端翻转一位，目的端同步后检测变化。两次翻转都落在相邻采样之间时会抵消。若事件不能丢，[StreamCCByToggle](https://github.com/SpinalHDL/SpinalHDL/blob/v1.15.0/lib/src/main/scala/spinal/lib/Stream.scala#L2060-L2099) 默认通过返回确认限制下一次接收，源端须遵守反压。 |
| 连续数据 | [StreamFifoCC](https://github.com/SpinalHDL/SpinalHDL/blob/v1.15.0/lib/src/main/scala/spinal/lib/Stream.scala#L1874-L1968) 以载荷类型、深度和读写域为参数。此实现要求深度至少为 2 且是 2 的幂。载荷走存储器，格雷码指针经同步器跨域。两端可见的占用量有延迟，不能要求同一时刻相等。 |

## 编译一次，分别管理每次运行

[SpinalSim](https://spinalhdl.github.io/SpinalDoc-RTD/master/SpinalHDL/Simulation/bootstraps.html#running-multiple-tests-on-the-same-hardware) 允许在同一个编译结果上多次调用 `doSim`。[v1.12.3](https://github.com/SpinalHDL/SpinalHDL/releases/tag/v1.12.3) 收录了一组相关修复。重复运行曾触发 [Verilator 5.x 崩溃](https://github.com/SpinalHDL/SpinalHDL/pull/1757)。随后 [#1773](https://github.com/SpinalHDL/SpinalHDL/pull/1773) 为解决 Windows/MSYS2 下仿真结束后进程挂起，引入显式仿真上下文和清理逻辑，作者确认也覆盖了重复运行问题，因而[撤回先前的延迟清理方案](https://github.com/SpinalHDL/SpinalHDL/pull/1785)。上游分别测试了并发时的[激励随机序列](https://github.com/SpinalHDL/SpinalHDL/blob/v1.15.0/tester/src/test/scala/spinal/tester/scalatest/SpinalSimRandomIsolationTester.scala#L131-L159)与[仿真器随机初值](https://github.com/SpinalHDL/SpinalHDL/blob/v1.15.0/tester/src/test/scala/spinal/tester/scalatest/VerilatorRandomIsolationTester.scala#L157-L175)。

## 给 Xumi 的验收用例

1. **复位与 CE**。目的时钟停止、业务 CE 为零时断言再撤销外部复位。两级同步器应保持复位，恢复时钟后在第二个有效沿提交释放。业务寄存器继续保持复位值，直到后续有效沿采到使能。
2. **展开缓存**。同一稳定电平同步器在两个域分别取 2 级和 3 级，先后改变实例顺序与一处域配置。核对寄存器级数、稳定输入的传播延迟和干净构建结果。
3. **事务完整性**。深度 4，读写周期分别取 7 和 5 个时间单位，阻塞读端直至写满，再排空并重复到指针回绕。按握手入队和出队，对照独立队列检查丢失、重复与乱序。把读端使能改由写端寄存器直驱，应报告控制路径跨域。
4. **仿真隔离**。对同一模型串行运行 A、B、A，再并发运行 A 和 B。固定每组初值、种子及输入向量，对照独立进程的逐拍结果。注入一次超时后重跑，验证能清理退出。分测首次编译、复用到首条断言的耗时与峰值内存。
