# 阶段 22 预登记

以第 19 阶段 `fe1fd44` 的七个试用组件为起点。只增加分组声明、普通 Xumi 试用模块和验证工具索引，不改原声明及历史结果。逻辑键由调用方显式绑定，单工程内每个源文件只归属一个库。分组入口与旧 Trial 分开使用，保留错误组合的拒绝。

| 调用点 | 独立预期与代价对照 | 首个故障 |
| --- | --- | --- |
| MaskedPick | 按位合并后选最低有效位，区分空、唯一和多个候选。对照固定八位直写和参数化写法 | 多请求直接全部选中，应在第一组输入 3 时由 1 变成 3 |
| Quantize | 补码按最近偶数舍入，保留正向进位，再饱和并按差值计削波量。对照固定小数位直写 | 逢半向上，第一组 +0.5 应由 0 变成 1 |
| GrantPair | 双源轮转，获选端接两个槽。满时只允许出队，切断下游就绪的组合回路。对照独立队列和显式状态实现 | 将下游就绪接回满槽的上游，满时第一次释放应报告提前接受 |
| StoredFifo | 在同域 FIFO 之前显式加一级，分开检查缓冲占用、沿前交付、满替换和复位取消 | 将中间就绪接到最终就绪，空 FIFO 下提前反压 |
| LevelMonitor | 电平采样仅用于单个稳态信号，复用 6b 的手写停钟、同时沿、释放和短脉冲预期 | 反接源电平，第 6 个事件的保持位错误 |

逐项核对逻辑导入、API 位宽、时钟与复位、可达图、定义来源、解释器及适用 ORC、四类硬件输出和通用综合前后轨迹。分别记录寄存器、组合单元、组合深度、存储口及反向就绪路径。无效参数、不可共存的库、旧映射和不支持的 ORC 请求分开验收。工具运行在测试侧，导入硬件不添加监视器。稳定发布及物理目标验收另计。

## 从仓库根重放

登记提交为 `7ddbd01`。离线检查使用 Python 3.10+ 标准库，核对输入与激励摘要、边界、三种版本的对应关系、监视器反例和[已存报告](results.json)。快速重放另需提供 Xumi 编译器，仍逐项检查接口、映射、来源、独立预期、五个源码变异与九次拒绝。

```sh
python3 -m unittest discover -s experiments/stage22 -t .
cargo build --locked --release
python3 -m experiments.stage22 --compiler target/release/xumi --quick
```

完整重放去掉 `--quick`，需要 Icarus Verilog、vvp 和 Yosys。显式指定 `--orc` 才执行 JIT 路径。可按[LLVM 21 构建说明](../../docs/stage-7d3.md)准备共享库，再运行以下命令。

```sh
cargo build --locked --release --features llvm-orc --target-dir target/stdlib-jit
python3 -m experiments.stage22 --compiler target/release/xumi \
  --orc target/stdlib-jit/release/xumi --json target/stdlib-replay.json
```

[生成器](cases.py)的种子为 2201 至 2204，事件另取 6b 的手写预期。[工程检查](project.py)把被测声明、实现及调用点复制到独立临时目录，每个变异只改一处。[执行器](runner.py)用相同参数的预期核对解释器和指定的 ORC。[硬件检查](hardware.py)对四种输出逐一比较映射摘要、综合前后轨迹和映射结构。默认参数的[直写对照](ref/)只用同名顶层，不能与被测例同时编译。目录下的 `results.json` 是固定版本的记录，请把新结果另存到 `target/`。编译器或综合工具更换后须分开复核摘要、首差和综合代价。

第 78 阶段修复了掩码覆盖时的未知位传播。上面的命令默认使用当前源码，对照[修复后结果](../stage78mask/after22.json)。加 `--rc1` 才在临时工程同一路径放入[旧 XMaskMerge](../stage78mask/before/XMaskMerge.xum)，复测原始 `results.json`。两次使用同一份静态 RC1 和可选 ORC 程序，各完成 184 次综合前后回放。原始的工具版本和两个程序摘要保持归档值，重建后单独对照。两版只有五组 MaskedPick 的源码、输出和硬件成本不同。8 位正常配置下，双 RTL 和 RTLIL 的组合单元由 90 增至 122，组合深度从 17 增至 18。gates 的单元由 78 增至 110，深度从 14 增至 15。这里的 0/1 输入检查与[未知位反例](../stage78mask/README.md)分开。
