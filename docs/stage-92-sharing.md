# 第 92 阶段　跨文件共享声明的工程对照

**先判断两处规则是否必须同时变化。** 两个工程的五个调用文件均生成了与手写版逐字节相同的普通 XDL。改动一份共享声明后，工具能查出两处未更新的输出，但无法判断使用者是否应该同时采用新规则。[反向试验](#反向试验)表明，原有例子不足以支持在语言中新增通用声明共享。使用模板时仍须对每个消费者执行过期检查，并用独立预期核对行为。

## 共享什么

| 工程 | 共同声明与消费位置 | 保留给工程的选择 |
| --- | --- | --- |
| 参数化流水线 | [Top](../experiments/stage92/sharing/pipe/Top.xdl.in) 与 [Stage](../experiments/stage92/sharing/pipe/Stage.xdl.in) 引入 [Link](../experiments/stage92/sharing/decls/demo/link.xdld)。Stage 与 [Register](../experiments/stage92/sharing/pipe/Register.xdl.in) 引入 [Word](../experiments/stage92/sharing/decls/demo/word.xdld) 和 [choose](../experiments/stage92/sharing/decls/demo/choose.xdld) | 同步复位、全局使能、停顿时保持与镜像支路的额外一位 |
| 区间监测与译码 | [Band](../experiments/stage92/sharing/monitor/Band.xdl.in) 和 [Window](../experiments/stage92/sharing/monitor/Window.xdl.in) 都调用 [inside](../experiments/stage92/sharing/decls/demo/range.xdld)，[顶层](../experiments/stage92/sharing/monitor/Monitor.xdl)分别接入读数和地址 | 传感器在区间外报警。地址译码器在命中时计算相对偏移，未命中时输出零 |

流水线以[第 91 阶段原工程](../experiments/stage91/composition/fixture/)为基础，手写与模板两版都在 Stage 增加一次 `choose` 调用。暂停时把寄存器输入置零，Register 仍用原使能保持旧值。逐拍预期沿用原工程，区分有效位、无效拍的数据、沿前输出和沿后状态。区间工程是为本轮新写的小型组合电路，枚举下界、上界、读数和地址，包含反向区间与相等端点。

`#use demo.word[W]` 明确依赖调用模块的同名宽度参数，`#use demo.choose` 使用已经展开的 Word。先展开记录，再展开方向接口和纯函数。工具从显式目录读取片段，映射文件保留片段和模板两端的路径、行号与文件摘要。编译器仍检查各模块的局部声明。没有增加跨文件类型身份、编译器级函数导入或共享运算硬件的承诺。

## 一次编辑怎样传播

| 共享修改 | 过期输出 | 常驻 V1 重新构建 / 复用的定义数 | 可观察结果 |
| --- | --- | ---: | --- |
| Word 交换有效位与数据的布局 | Register、Stage | 5 / 0 | 两种位宽的 Register 和 Stage 都变，Top 随之失效。具名字段重放相同 |
| Link 交换数据与有效位的声明顺序 | Stage、Top | 3 / 2 | 两个 Register 特化复用。按名接线行为相同，双 RTL 顶层均从 data 在前改为 valid 在前，按位置接线的外部调用须复核 |
| inside 将上界从排除改为包含 | Band、Window | 3 / 0 | 两条计算路径和 Monitor 都重编。签名未变，命中条件与报警边界均变 |

每次修改从基础版开始，复原后再测下一项。两组分别在重复请求时复用全部 5 和 3 个定义，撤销编辑后映射、硬件输出与轨迹恢复。流水线按 `(N,W)` 取 `(1,1)`、`(3,3)`、`(4,33)`，每点 15 拍。各点三种布局的 Verilog 经 Yosys `synth -flatten -noabc` 分别得到 2、12、136 个单元，全部为触发器。计数来自优化后的顶层，不按源码寄存器逐一累加。

| 区间位宽 | 每次输入组数 | 仅更新 Band 的错误组数 | 上界排除 → 包含的通用单元 |
| ---: | ---: | ---: | ---: |
| 1 | 16，全量 | 6 | 29 → 31 |
| 3 | 4096，全量 | 288 | 73 → 79 |
| 13 | 1296，四个输入各取 6 个值 | 126 | 321 → 333 |

表中的面积变化来自比较条件变化。手写与生成版在同一条件下的四路输出完全相同。这里没有器件映射、物理时序、未知值传播或人工编辑效率结论。

## 漏改和错误定位

- 只改手写 Register 的 Word 会在 Stage 第 8 行拒绝记录连接，诊断为 `E_TYPE`。只改 Band 的区间规则仍能展开。最早的差异出现在第一组全零输入，新规则要求 `hit=1`，沿用旧规则的 Window 给出 0。另把整条轨迹按混用两套规则的独立预期重放，确认表中的错误组数。
- 分别在两个共享函数内引用不存在的 `absent`，验证 `E_NAME` 回指片段第 1 行和两个消费者各自的 `#use` 行。每次失败后，原有 XDL 和映射文件的摘要均不变，修正后再次检查通过。这验证单个输出对的失败保护。跨文件同时发布仍需工程构建工具协调。

## 反向试验

原测预先规定监测与译码同步换规则，因而把单独修改 Band 计作漏改。现在保持程序、位宽和输入不变，增加第二份需求。传感器允许采样值恰好落在上限，地址窗仍排除上限，使相邻窗口可以在同一地址交界。用 3 位全量输入分别检查两种修改。

| 预期行为 | 共享函数统一改成含上限 | 只改 Band 的局部函数 |
| --- | ---: | ---: |
| 传感器、地址窗都包含上限 | 0 / 4,096 错误 | 288 / 4,096 错误 |
| 只有传感器包含上限 | 288 / 4,096 错误 | 0 / 4,096 错误 |

两种修改都编译成功，顶层签名相同，模板的过期检查通过。取 lo=2、hi=5、sample=addr=5，第二份需求下应当不报警且地址未命中。统一修改却产生 hit=1、offset=3。两份逻辑今天写法相同，无法据此推断同属一条规则。共用函数也可以通过拆开调用或显式传策略处理分歧，这里只比较表中两种编辑。

**复用的替代方案。** 同一条规则确实应当一起修改时，把比较放入同库私有的组合模块 InRange，Band 和 Window 各例化一次。两种边界、三种位宽合计 10,816 组输入，顶层签名、轨迹和通用单元数都与各自局部函数版本一致。多出内部实例层次，不能据此保证共享物理比较器。

**类型与方向检查的取舍。** 原流水线只有 Register 调用 choose，[第二处调用](../experiments/stage92/sharing/layout.py)为复用试验增加。补测保留 Stage 和 Register 层次，让 Link 只属于 Top，Word 与 choose 只属于 Register，中间按字段接线。三种配置共 45 拍，顶层签名、实例路径、首级 bank.saved 和 2、12、136 个触发器均保留。内部端口改名，Stage 的 6 项接口字段元数据消失。显式字段仍有输入输出方向，但缺少原接口分组信息。需要保留这类检查时，可以继续用具名接口并接受少量局部重复。

**设计判断。** 不以重复行数作为新增语言机制的依据。现有 `#use` 限制了嵌套与条件展开，但片段仍按顺序进入调用方作用域，且依赖同名参数。限制在同一库也无法消除这些依赖。建议保持可选工具的边界，不引入头文件、前置声明、隐式工程共享或单独维护的声明副本。若独立工程确有无法保留的接口身份检查，再单独评估引用一份完整定义的必要性。

[复测脚本](../experiments/stage92/sharing/ownership.py) `366a4532` 使用临时目录。每份实现用解释器、Verilog、SystemVerilog 和两级 RTLIL 对照相应预期。错配数由解释轨迹对照两份需求统计。通用成本按 Verilog 的 Yosys `synth -flatten -noabc` 计数。以上均为公开复测，未测试器件时序、独立编辑效率或新语言语义。

## 复测

[脚本和归档](../experiments/stage92/sharing/results.json)见提交 `609c0faa`。在仓库根使用 Python 3.11、Icarus 12 和 Yosys 0.52。实跑按归档核对编译器摘要，默认选择 `target/release/xdl`。更换编译器后只改变程序摘要，增加映射自校验后仅映射摘要改变。60 次回放与各项诊断均一致。换程序需要单独保存新结果。

```sh
source target/p38/env.sh
python3 -m unittest discover -s experiments/stage92/sharing -t .
python3 -m experiments.stage92.sharing
python3 -m experiments.stage92.sharing.ownership
```

[准备脚本](../experiments/stage92/sharing/layout.py)在临时目录分开构造手写与生成树。[比较脚本](../experiments/stage92/sharing/__main__.py)对照冷启动、原地编辑、热请求和修复，逐项比较签名、IR、netmap、双 RTL、两种 RTLIL 和解释轨迹。每组相同产物仅回放一份。[硬件检查](../experiments/stage92/sharing/hardware.py)直接执行双 RTL，两个 RTLIL 输出先经 Yosys 转成 Verilog，再用 Icarus 逐位对照同一组预期。共 6 组参数、15 个状态、60 次硬件回放。
