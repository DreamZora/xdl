# Chisel 的定义复用、时钟域与验证边界

以 [Chisel v7.17.0](https://github.com/chipsalliance/chisel/releases/tag/v7.17.0) 源码和测试为准。以下是静态分析，未运行 Chisel 或测量性能。对 Xumi 最有价值的经验是把**电路定义、实例身份、时钟域约束**分开保存。相同逻辑可以共享展开结果，每个实例仍有自己的状态、时钟接线和报错位置。

## 一次展开能省下什么

[参数化 FIFO](https://www.chisel-lang.org/docs/explanations/polymorphism-and-parameterization)用元素类型和深度描述一族电路。若每次构造模块都先运行完整生成器，后端再合并重复电路，前端已经付出了多次展开的成本。[Instantiate 实现](https://github.com/chipsalliance/chisel/blob/v7.17.0/core/src/main/scala/chisel3/experimental/hierarchy/Instantiate.scala#L44-L123)在构造定义之前查缓存。键包括实参、模块类型、命名前缀和是否省略层块。未绑定的硬件类型按类型等价判断，字面量还要比较值。实例保留调用处位置，共享定义避免绑定到首次调用处。

[InstantiateSpec](https://github.com/chipsalliance/chisel/blob/v7.17.0/src/test/scala/chiselTests/experimental/hierarchy/InstantiateSpec.scala#L427-L492)专门检查同一 JVM 内两次展开不共享此缓存。对 Xumi，应分别测一次构建内的特化复用和编辑后的增量复用。后者还须追踪被引用定义、外部输入及配置变化。直接沿用宿主对象的相等规则，会让同一硬件描述因包装方式不同而错失复用。

## 换时钟、换复位与跨域传输

[多时钟作用域](https://www.chisel-lang.org/docs/explanations/multi-clock)里的 `withClock(b)` 切换寄存器及子模块的隐式时钟，继续沿用外层复位。`withClockAndReset(b, rb)` 同时替换两者。[复位规则](https://www.chisel-lang.org/docs/explanations/reset)让 `RegInit` 配合 `Bool` 或 `AsyncReset` 生成同步或异步复位。抽象 `Reset` 在 FIRRTL 中按连接推断，同时遇到两种具体约束会报错。仅切换时钟时，应特别审查继承的复位如何在新域释放。

[MultiClockSpec](https://github.com/chipsalliance/chisel/blob/v7.17.0/src/test/scala/chiselTests/MultiClockSpec.scala#L140-L201)还覆盖存储器声明与访问端口分属不同时钟作用域的情形。隐式选钟会触发警告，显式传入端口时钟可消除该警告。Xumi 在审查双口存储器时应逐端口记录采样域，另行规定同址读写冲突的行为。

[ClockDomain 源码](https://github.com/chipsalliance/chisel/blob/v7.17.0/core/src/main/scala/chisel3/domains/ClockDomain.scala#L20-L124)用名称、来源和关系描述时钟域。在该 API 的术语中，同源、相位关系确定的 2∶1 属于 synchronous，4∶3 属于 rational。[域断言测试](https://github.com/chipsalliance/chisel/blob/v7.17.0/src/test/scala/chiselTests/DomainSpec.scala#L610-L660)显式开启域推断，验证前一种要求会拒绝 4∶3，允许两种关系的断言仍会拒绝来源不同的时钟。断言检查声明的关系。跨域数据传输仍需恰当的同步电路，实际相位与时序约束须由目标工具核验。

### v7.17.0 修复的域标注丢失

[#5507 的复现](https://github.com/chipsalliance/chisel/issues/5507)把域关联到聚合导线的 `w.clock`。旧检查沿字段找到父导线，允许关联，输出时却丢失了字段标注。[修复 #5548](https://github.com/chipsalliance/chisel/pull/5548)改查[直接绑定](https://github.com/chipsalliance/chisel/blob/v7.17.0/core/src/main/scala/chisel3/Module.scala#L625-L647)。[成对测试](https://github.com/chipsalliance/chisel/blob/v7.17.0/src/test/scala/chiselTests/DomainSpec.scala#L471-L498)要求字段关联在展开时报错，整条聚合导线关联则必须出现在 CHIRRTL 中。只检查编译成功会漏掉这类约束丢失。

## 编译阶段和验证入口

[ChiselStage](https://github.com/chipsalliance/chisel/blob/v7.17.0/src/main/scala/circt/stage/ChiselStage.scala#L92-L240)能输出 CHIRRTL、FIRRTL 和 HW 方言、SystemVerilog 及 BTOR2。[CIRCT 调用阶段](https://github.com/chipsalliance/chisel/blob/v7.17.0/src/main/scala/circt/stage/phases/CIRCT.scala#L165-L168)对 CHIRRTL 提前返回，便于先查展开结果，再查后端转换。HW 方言输出尚不能证明工艺映射完成。[ChiselSim](https://www.chisel-lang.org/docs/explanations/testing)借助 Verilator 或 VCS 仿真生成的 SystemVerilog。`simulate` 会先初始化模块，`simulateRaw` 由测试自行驱动。调试复位异常时应从首个事件记录激励，避免默认初始化掩盖差异。

## 给 Xumi 的三项验收建议

以下均为待建用例，沿用[时钟与复位契约](../clocking.md)。

1. 交错实例化 64 个同型计数器，位宽分 8、16 两组。固定其他配置，检查仅展开两份定义。只使能第 17 个实例，核对其他实例保持原值。调换实例顺序后，诊断仍指向实际调用点。
2. 让源域的使能经聚合字段及别名控制另一域的寄存器。要求指出源、目的和中间字段。若暂不支持字段级域关联，在标注处拒绝。对支持的整组关联，检查展开后的域信息。
3. 让两个已置 1 的寄存器分别采用同步和异步复位。停钟后断言复位并保持到下个有效沿。沿前应分别为 1、0，沿后均为 0。以此独立预期核对仿真、RTL 和可用网表，记录首个失配事件与源位置。
