# 8b.4 整机硬件回放

从仓库根目录运行。完整重放需要 Python 3.10+、Linux、GNU time、Yosys、Icarus Verilog 和默认 release 构建。

```sh
cargo build --locked --release
python3 -m unittest discover -s experiments/stage8b/system_hw -t .
python3 -m experiments.stage8b.system_hw --compiler target/release/xdl \
  --only r4c/basic --target rtlil
python3 -m experiments.stage8b.system_hw --compiler target/release/xdl --jobs 4 \
  --json target/storage-system-hw.json --cost target/storage-system-cost.json
```

`--only`、`--target` 均可重复。默认在单个工作进程中依次重放十个工程配置与四种输出。每个任务独占临时目录，较大的配置有上百个子实例。并行度应按可用内存和 CPU 调整。可选的 `--cost` 单列一次冷导出、Yosys 读回与综合、两次 Icarus 解析及回放的耗时。并行运行会互相干扰，这些单次读数仅用于定位开销。

## 每条路径检查什么

1. [整机生成器](../system/__init__.py)依据 R4c 和 R6a.2 归档核对源文件、固件、原拍号和事务。检查预期向量能恢复原观察结果、全部 ROM 和最终 RAM。各格式共用相同的输入与观察点，编译器通过命令行显式接收两个镜像，导出时清空 `PATH`。
2. 双 RTL 分别按 Verilog-2001 和 SystemVerilog 单独解析。Yosys 在 `proc; memory_share; memory_collect` 后读回端口和初值。两个直接输出用 `read_rtlil` 保留原始单元，转写 Verilog 仅用于 Icarus 重放。按位查父子连线、两路总线、控制和观察端口，另查中断传递到 CSR 的实际路径。
3. 核对 256×32 ROM 的组合读和 RAM 的组合读、上升沿写，恢复全部初值。对直接门级逐行核对 ROM 常量和 RAM 的 8,192 个独立使能触发器。重新加载原设计进行 `synth -flatten -noabc`，检查端口、组合环、锁存器和残留存储单元。综合后统计通用门和触发器，剔除层次元数据。
4. 每份输出和它的综合网表各回放一次。测试台只驱动外部引脚，比较每次上升沿前后的全部输出，跳过首次复位前的未定义状态。错误报告给出首个拍号、沿前或沿后、信号名和逐位差异，未知位同样失败。执行结束后在复位下复用原读口，连续 256 拍从地址 0 扫描到 255，同步核对 ROM 与 RAM 含保护区。

## 复核范围

`--json` 只在所选任务全部成功后写入。用以下命令检查完整归档的十组独立预期、四条路径、存储形状与覆盖计数。第二条还重新导出全部产物并比对字节数和 SHA-256，需要 GNU time。两条命令均省略综合和仿真，行为复测请执行上方完整重放。

```sh
python3 -m experiments.stage8b.system_hw --check docs/measurements/storage-system-hw.json
python3 -m experiments.stage8b.system_hw --check docs/measurements/storage-system-hw.json \
  --compiler target/release/xdl
```

覆盖为固定固件与确定刺激的逐拍对照。每个格式的综合前后分别计数，不能将总拍数当作独立输入规模。器件存储映射、实际频率、面积、时序收敛和任意输入的形式等价均在此实验范围之外。
