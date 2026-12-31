# 第 91 阶段　公开工程中哪些写法值得复用

**优先验证舍入与饱和的参数范围，同时明确缓冲器的空载输出。** 现有语法能表达本次抽取的六个模块。替换时遇到的实际问题是正式库的参数边界、接口在无效周期的行为以及存储结构的代价。仅凭这些样本，没有给语言核心增加运算符或协议语法的依据。

下文保留 1.0.1 的初始结果。开发版已用[正式库重新验证 26 位量化](stage-91-parameters.md)，原先的 E_CONSTRAINT 改为提醒。保留工程舍入，仅更换限幅后，Quant 和 Writeback 分别减少 57 个通用单元。

## 样本与判据

按[开始时固定的基线](stage-91.md)取 26 个公开工程目录和两个队列依赖，共 97 个 Xumi 文件。范围逐项见[脚本中的 SAMPLE 与 SOURCES](../experiments/stage91/projects/__main__.py#L11-L15)。去掉行注释后查行首，找到 97 条 `module`、161 条 `inst`、76 条 `sync`、541 条 `reg` 和 18 条 `ram`。`import`、`struct`、`enum`、`fn`、静态 `for` 与 `if`、`interface` 均为零。这些数据只帮助挑选历史写法。单行内嵌声明可能漏计，行数不代表展开实例数，也无法识别命令行提供的依赖。专门的语法和库示例、其他目录、外部用户工程与保留任务均未纳入。

从中抽取可独立给出输入输出预期的六个边界。每次仅在临时目录替换一个模块，保留调用者和公开端口。正式根 `stdlib` 与[试用根](../experiments/stdlib/README.md)分开传入。解释器逐项检查期望值，组合模块另对生成的 Verilog 做二态全输入 SAT 等价检查。单元数来自 Yosys 0.52 的 `synth -flatten -noabc`，排除 `$scopeinfo`，包含触发器。

| 真实边界和替换 | 已知输入对照 | 局部单元 | 调用者单元 |
| --- | --- | ---: | ---: |
| [Butterfly8](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/fft/Butterfly8.xdl#L6-L12) 的两个实例改成调用两次局部纯函数，返回带结果和截限位的记录 | 518 组，SAT 通过 | 209 → 209 | [Fft4](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/fft/Fft4.xdl#L22-L34) 1816 → 1816 |
| [Narrow8](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/fft/Narrow8.xdl#L6-L13) 只换正式 XNarrow，另测试用 XRoundEven 与 XNarrow 组合 | 两版各遍历 1024 组，SAT 均通过 | 49 → 49 → 49 | Fft4 三版均 1816 |
| [Quant](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/conv/Quant.xdl#L5-L24) 保留偏置与乘三，换试用舍入和饱和 | 22424 组，SAT 通过 | 720 → 670 | [Writeback](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/conv/Writeback.xdl#L26-L34) 1962 → 1912 |
| [Slot](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/noc/Slot.xdl#L5-L13) 换正式 XStored，补空载清零 | 256 拍 | 28 → 28 | [Fabric](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/noc/Fabric.xdl#L18-L28) 226 → 226 |
| [Fifo2](../examples/fifo2/next.xum#L5-L24) 换试用 XFifo，8 位深度 2 | 256 拍，调用者另验 33 拍 | 50 → 61 | [UartTx](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/uart/UartTx.xdl#L16-L26) 112 → 123 |
| [Fifo](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/storage/fifo.xdl#L7-L26) 换试用 XFifo，17 位深度 3 | 256 拍 | 168 → 168 | [BufferedRle](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/rle_fifo/BufferedRle.xdl#L13-L21) 413 → 413 |

两个 FFT 实验共用同一工程和原版。调用者列只比较综合后结构，只有 UartTx 额外重放[现有短例](../examples/uart/short.jsonl)。SAT 覆盖各组合模块的输出，不含流水线状态。队列由独立软件队列给出预期，首次复位后每拍分别比较沿前与沿后，覆盖空队列、满时阻塞、同拍消费与替换、非空复位。未检查未知位、综合后行为、器件面积、布线时序或编辑效率。

## 两个可复现的替换错误

- **卷积量化。** 保留原舍入时，26 位结果传入正式 [XNarrow（现名 narrow）](../stdlib/std/narrow.xum#L3-L6)，展开报 `E_CONSTRAINT`，指出 `26 <= 13` 不成立。正式输入只允许 9 或 13 位。另一次完整替换用[试用 XRoundEven](../experiments/stdlib/std/XRoundEven.xum#L1-L15) 处理 34 位、8 位小数，结果为 27 位，保留进位后交给试用 XNarrow。两次实验分别回答旧接口能否直接用、新组合与原算法是否等价。不能把减少的 50 个单元归功于其中一个组件。
- **路由器空槽。** 复位、接收 1445、无新输入时消费，第三拍沿后 `active=0`。直接接出正式 [XStored（现名 stored）](../stdlib/std/stored.xum#L1-L15) 的载荷会报 `E_MISMATCH`，`packet` 期待 0，实际 1445。旧值可见符合该组件的合同。边界改为 `buf.valid_out ? buf.data_out : 0` 后通过。Fabric 内四个 Slot 只算一处设计选择。

## 第 92 阶段选型依据

1. **数值组件分开验证。** 最近偶数舍入依赖保留位的奇偶、中点以下是否还有非零位和进位宽度。FFT 可选除二，卷积固定除 256，[定点流水](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/dsp/FixedPipe.xdl#L23-L50) 除 128 并在舍入、饱和之间保存 10 位。库可提供组合步骤，工程保留缩放、偏置、寄存边界和停顿。先复核 9、17、34 位输入的进位、负半值、截限及未用输出，再决定扩宽参数。17 位试用舍入会返回 11 位，接原寄存器前须证明上位冗余。此处只审阅定点流水源码。保留[历史 FFT 成本复测](narrow-fix.md)与[改宽反例](stage-80.md)，同类算术的多次出现不能代替独立用途验证。
2. **流控与存储按行为和结构选型。** 单槽文档应给出有效位保护用法。UART 发送端在停止位结束沿取下一字节。新旧队列都能满时同拍替换，但局部触发器从 18 增至 21，发送顶层从 33 增至 36。RLE 的原队列与[试用 XFifo](../experiments/stdlib/trial/XFifo.xum)只差模块名，脚本逐字核对。该结果不能证明独立实现收敛。后续比较浅寄存器队列和存储阵列时固定延迟、直通、反压和无效数据合同。[分块队列](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/conv/TileQueue.xdl#L25-L54)要等多个存储体写齐并处理尾块，保留在工程。
3. **优先复用无副作用的组合计算。** [GPIO](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/mcu/ApbGpio.xdl#L16-L20)逐字节选新旧值，[共享存储](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/dma/SharedRam.xdl#L116-L127)则把四位使能展开为写掩码。可另测使能扩展，保留原生带掩码写端口，避免凭相似表达引入读改写。[总线授权](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/interconnect/BusGrant.xdl#L6-L14)可停用并切换优先级，[合流器](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/noc/Merge.xdl#L9-L23)接收时存数据并更新轮次。授权、接收和最终交付的时点不同，暂不合并策略。这些是源码审阅线索，未做替换实验。

## 复测

在仓库根使用 Python 3.11 和 Yosys 0.52。离线单测复核样本摘要、向量、方向性结论和反例。实跑需要指定编译器，`kit` 指向解包后的 1.0.1 目录。脚本及[发行版实测归档](../experiments/stage91/projects/results.json)见提交 `3fcd1514`。两次实跑除程序摘要外结果一致。

```sh
python3 -m unittest discover -s experiments/stage91/projects -t .
python3 -m experiments.stage91.projects --compiler "$kit/xdl" --out target/projects-kit.json
python3 -m experiments.stage91.projects --compiler target/v101/revised/matrix/default/release/xdl --out target/projects-local.json
diff -u experiments/stage91/projects/results.json target/projects-kit.json
diff -u -I compiler_sha256 target/projects-kit.json target/projects-local.json
```
