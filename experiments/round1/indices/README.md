# F03 与 F08 的坐标、布局和选择

在[第一轮预登记](../../../docs/round1-protocol.md)的 `8bb8a97bde72` 上，用 `ce90950` 对照真实接线，`ef86a77` 增加独立硬件实验。目标是分清展开期接线和运行期选择，避免下标隐藏额外硬件。本轮只交付 Python 展开与核对工具。

## 规则与结果

[View](layout.py) 给出外维在前的正整数形状、元素位宽和第一个元素在高端还是低端。反向只调换元素位置。`View("data", (2, 3), 5, "lsb").at(1, 2)` 生成 `slice(data, 29, 25)`。越界、秩不符和把信号当坐标均拒绝。`Index("sel", 2)` 的链若只有三项就要求显式回退值，选择树要求调用方交齐四个叶子。工程决定零号寄存器、独热优先顺序和填充值。单次选择没有隐含寄存器或存储端口。

[逐段核对](compare.py)重新生成以下关键源片段，要求每段原样且唯一出现。[记录](results.json)给出行范围和测试结果。既有工程复跑 Rust 解释器，未给这些工程重复计算四种输出成本。

- [Input4](../../../examples/tiny_tpu/Input4.xdl) 第 12～20 行转置，[Controller4](../../../examples/tiny_tpu/Controller4.xdl) 第 32～39 行按动态列号读数，[Array4](../../../examples/tiny_tpu/Array4.xdl) 第 13～16 行提取独热使能。分别重放 516、152、50 个显式事件。
- [RegFile](../../../examples/rv32/RegFile.xdl) 的两个读口各展开 31 个选择，完全保留已有生成器的范围名。1,187 拍覆盖全部地址对、同址写、零号寄存器及复位。
- [控制器](../../interrupts/controller.py)按 1～32 路生成选择编码，合计 9,414 拍。[分组集中器](../../irq_scale/generate.py)核对每一路事件下标、挂起位拼接与双读口。30、31、32 组共 4,347 拍，用独立标记区分每路。另验 30→31→32→31→30，初建后每次只重建顶层，回退与干净构建相同。10 步编辑中改共享复位重建三个定义，改组掩码重建两个，旧预期和错误叶引用分别报 `E_MISMATCH` 和 `E_NAME`。

[非方阵试验](probe.py)每个实现复位后对 30 个输入位逐位单热点，分别试四个列号，共 121 拍。逐拍核对沿前后，在解释器、ORC、四种输出综合前后共十条路径一致。所有版本只在输出寄存一次。Yosys 0.52 执行 `synth -flatten -noabc`，四种来源的结果相同。

| 选择方式 | 展开行数 / 字节 | 触发器 | 其他单元 |
| --- | ---: | ---: | ---: |
| 固定第零列 | 10 / 272 | 10 | 0 |
| 动态链，越界读零 | 10 / 403 | 10 | 35 |
| 动态树，第四叶补零 | 13 / 517 | 10 | 30 |

两种动态实现逐字节共用激励和预期。固定列忽略列号，单列展示接线成本。动态链反转元素顺序时第 2 拍沿后 `q` 应为 1，实得 0。越界误读首列时第 5 拍沿后应为 0，实得 1。十条路径均捕获这两处偏差。两种错误都能编译，逻辑规模也未变。

## 成本与取舍

公共展开 79 行，工程对照 70 行。[测量](cost.py)在同一 Python 进程交错 101 轮，[原始纳秒值](cost.json)升序第 51、96 项为 P50、P95。生成三份 Column 各用 24.3/40.5、20.2/39.6、21.2/34.2 微秒。对照全部已有源码含读文件和运行原生成器用 5.07/7.56 毫秒。测量期间有并行工作，未计程序启动、编译或仿真。

**保留工具试验，重排和选择树先留库。** 当前静态视图可拒绝错误维度与混用求值阶段。调用者仍须核对实际位宽和端序，定位只到展开行。已有生成器也能表达同样结构。动态选择需要明示越界策略，暂缓统一下标语法。8b、N3 再查尾块、端口冲突与状态身份。未测物理面积、时序、独立迁移及人和 AI 编辑收益。

## 从仓库根运行

Python 3.10+。`--quick` 只核对片段并重放新电路的解释器。完整测试使用 Linux、Icarus、Yosys，下面另启用 [LLVM ORC](../../../docs/stage-7d3.md)。

```sh
python3 -m unittest experiments.round1.indices.test_indices
python3 -m experiments.round1.indices.cost
cargo build --release --locked
python3 -m experiments.round1.indices --compiler target/release/xdl --quick
cargo build --release --locked --features llvm-orc --target-dir target/idx-orc
python3 -m experiments.round1.indices --compiler target/release/xdl --orc target/idx-orc/release/xdl
```
