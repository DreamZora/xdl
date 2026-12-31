# 阶段 13 预登记

基线为 `f3d6050`，沿用[分层约定](../../docs/stdlib-plan.md)。仅交付普通 Xumi 的试用文件。新增库不依赖实验语法、生成器、项目 IP 或目标包，显式列出所需文件。先独立试验，集成时用当时的交付编译器重放。既有工程迁移及稳定性判断另记。

| 公开模块 | 预期与边界 | 注入故障与判据 |
| --- | --- | --- |
| XMaskMerge | 等宽按位替换和变化标志，逐位独立选择。零掩码、全掩码、交替掩码和等值替换 | 漏掩码，未选位被改 |
| XExtend | W 位向量分别补 E 个零或符号位，1 ≤ E ≤ W。按补码整数取模复核 | 将符号位当零，负数的高位不符 |
| XNarrow | W 位到 N 位，2 ≤ N < W。分别给低位和有符号饱和结果及溢出标志 | 越界仍截低位，正边界加一应夹紧 |
| XRoundRobin | 同 [Grant](../../examples/round_robin/Grant.xdl) 端口，宽度可配。对照保留获选方的轮转队列，空、单源、抢占、阻塞与交付 | 固定优先使双请求第二次交付错误 |
| XStored | 参考[第二轮边界归零](../round2/elastic/README.md)。单槽，无直通，检查同沿替换、停顿、取消、空时保留旧载荷 | 阻塞时覆盖造成在途项变化 |
| XFifo | 与[原队列](../../examples/storage/fifo.xdl)相同，深度一和非二次幂。用独立队列核对每次握手、满替换、回绕、复位和排空 | 满时不许替换，沿前就绪错误 |
| XLevelSync | 复用[双域输入](../../examples/clocks/level.jsonl)与独立预期，查首次复位前未知、停钟、短脉冲遗漏、同时沿、释放中再次复位 | 源采样反相，首次非复位源采样出错。另测绕过同步器受控拒绝 |

正例与七个实际文件变异均对照解释器和四种硬件输出。分别以各自语言模式解析两种 RTL，字级与通用门级直接读取 RTLIL，Yosys 通用综合前后用 Icarus 对照同一参考，变异须一致命中首个样本、相位、信号、期望和实值。隐式时钟检查沿前和沿后，首次复位前无合同的引脚除外。适用二态轨迹另测 ORC，拒绝和未测分列。核对非法参数、来源、按需接入、状态、逻辑深度、存储与同步器标记。使用实际调用者检查库文件改动、出错、切回及冷热结果。

## 从仓库根复测

需要 Python 3.10+，完整硬件对照使用 Icarus 的 `iverilog`、`vvp` 和 Yosys。资源检查固定 Yosys 0.52 的通用综合流程和读地址寄存器形态。下列前三条命令分别构建默认工具、运行解释器和工程短测、离线核对[完整归档](results.json)。短测仍导出四种硬件检查冷热一致，不调用外部综合和仿真工具。

```sh
cargo build --release --locked
python3 -m experiments.stage13 --compiler target/release/xumi --quick
python3 -m unittest discover -s experiments/stage13 -t .
python3 -m experiments.stage13 --compiler target/release/xumi --json target/library.json
```

可选 ORC 在 Linux x86-64 按[运行环境](../../docs/stage-7d3.md)准备 LLVM 21 共享库与 llvm-config。保留默认编译器，另建一份支持 ORC 的程序。

```sh
cargo build --locked --release --features llvm-orc --target-dir target/library-jit
python3 -m experiments.stage13 --compiler target/release/xumi \
  --orc target/library-jit/release/xumi --json target/library-orc.json
```

- [独立预期](cases.py)使用整数模型、服务顺序、现有 8b 双端队列和 6b 手写事件。首差从 1 起算。正例按完整样本计数，故障仅要求一致命中首差，不能把文件中的后续样本计作已验证。
- [执行与映射](replay.py)只在临时目录内变异库文件。核对实际引擎、诊断、所有正确前缀、输出摘要及每个实例的参数、声明和调用行。[工程检查](project.py)在六次常驻请求中对照独立进程。指定未调用的文件时，文件加入输入摘要，电路保持原样。
- [硬件](hardware.py)在双 RTL 上直接运行原文件。两种网表以 `read_rtlil` 读入并导成 Verilog 供 Icarus 重放。四路分别经 `synth -flatten -noabc` 再重放。同步器用显式事件，其余仿真用 `--sim`。最长组合深度按单比特通用门有向图求得，止于寄存器或输入。另从下游就绪到上游就绪追踪组合路径。
- [结果与取舍](../../docs/stage-13.md)列出实际运行的路径。省略 `--orc` 时报告为 `not_run`。测试只假设已知数据引脚，电平桥首次复位前的指定未知输出除外。

当前默认使用[掩码合并修正](../stage78mask/README.md)后的库，[完整结果](../stage78mask/after13.json)单列。使用 `--rc1` 恢复[单弃位饱和修正](../../docs/narrow-fix.md)后、掩码修正前的[中间版本](../narrow_fix/current13.json)。使用 `--historical` 恢复原始 XNarrow 和 XMaskMerge，复查 13 和 18。各组按各自源码、同一掩码漏写效果和首个故障信号独立核对。
