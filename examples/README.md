# XDL 电路示例

在仓库根目录运行。将 `xdl` 放入 PATH；从源码构建时可用 `target/release/xdl`。工程清单已列出所需的子模块、库根、约束和镜像。

## 从一盏灯开始

```sh
xdl examples/blink/compare/Blink.xdl --emit sv > Blink.sv
xdl project examples/xdl.toml --config blink
xdl project examples/xdl.toml --matrix
```

[第一条](blink/compare/Blink.xdl)生成 **50 MHz → 2 Hz** 的硬件。半周期为 `50_000_000 / (2 * 2)`，编译期精确整除，电路里只有计数和翻转逻辑。

[第二条](blink/cycle.jsonl)把输入改为 12 Hz：复位后每 3 拍翻转一次，七次采样依次读出 `0 0 0 1 1 1 0`。[第三条](xdl.toml)检查全部 14 个基础电路。用 `--config 名称` 单独运行：

| 想看什么 | 配置与源码 |
| --- | --- |
| 进位、回绕与优先级 | [adder](adder/next.xdl) · [alu](alu/next.xdl) · [mux](mux/next.xdl) · [encoder](encoder/next.xdl) |
| 分频、复位与使能 | [blink](blink/compare/Blink.xdl) · [blink_reset](blink/next.xdl) · [counter](counter/next.xdl) · [shift](shift/next.xdl) · [pwm](pwm/next.xdl) |
| 边沿与序列识别 | [edge_detect](edge_detect/next.xdl) · [detect101](detect101/next.xdl) |
| 流水、反压与仲裁 | [pipeline](pipeline/next.xdl) · [elastic](elastic/next.xdl) · [fifo2](fifo2/next.xdl) · [arbiter](arbiter/next.xdl) |

## 改一个参数，查一次行为

```sh
xdl examples/encoder/next.xdl -P W=65 --emit sv
xdl examples/arbiter/next.xdl --verify --sim examples/arbiter/contention.jsonl
xdl project examples/clocks/xdl.toml --matrix --events
```

- **改位宽**：65 路优先编码的索引自动变为 7 位。没有请求时先看 `valid`，不能只看索引。
- **查断言**：两方连续请求时，检查授权互斥且不漏应答。`--verify` 还会报告竞争条件是否真的发生过。
- **看时钟**：`--sim` 按隐式时钟推进；`--events` 显式给出每个时刻的电平。看[同一波形的不同采样结果](clocks/)，包括单独运行的双沿仿真。

## 选一个工程

例如，执行 `xdl project examples/fft/xdl.toml --matrix` 检查 FFT 的三个配置。下表给出各目录的 `xdl.toml` 所需选项。向量中 `before` 检查沿前交付，`expect` 检查更新后的输出。

| 主题 | 工程 | 选项 |
| --- | --- | --- |
| 编译期与类型 | [布局与对齐](compile_time/frame.xdl) · [泛型全积](stage46h/Products.xdl) · [归约树](native/) · [二维数组采样](sampling/) | `--matrix` |
| 标准库与自定义库 | [标准库](std/) · [逻辑导入](imports/) | `--matrix` |
| 依赖选择 | [跨包复用](stage47f/) · [奇偶校验](stage81/) · [位窗读写](word_view/ProductView.xdl) | `--locked` |
| 层次与时序 | [实例参数](hierarchy/xdl.toml) · [来源映射](mapping/xdl.toml) · [时序预算](timing/) · [UART](uart/) | `--matrix` |
| 时钟与复位 | [异步复位](async_hierarchy/) · [沿与保持](stage10/xdl.toml) · [双域握手](stage61/xdl.toml) · [排队](stage64/xdl.toml) · [单侧重启](stage65/xdl.toml) | `--events` |
| 跨域传输 | [异步 FIFO](stage8c/) · [交付恢复](stage67/) | `--matrix --events` |
| 存储与流 | [ROM 与 RAM](storage/) · [同址读写](stage46i/) · [行缓存](window/) · [图像滤波](video/) · [游程编码](rle/) · [带队列的编码器](rle_fifo/) | 见各目录 |
| 数值电路 | [补码比较](signed/xdl.toml) · [乘加](mac/xdl.toml) | 无 |
| 信号处理 | [FIR、定点、CORDIC](dsp/xdl.toml) · [FFT](fft/xdl.toml) · [稳定排序](sortnet/) | `--matrix` |
| 总线与外设 | [本地总线](local_bus/) · [AXI4-Lite](axi_lite/) · [互连和 C 头文件](interconnect/) · [轮询发送](round_robin/xdl.toml) · [串口时序](stage11/xdl.toml) | 无 |
| 系统集成 | [AHB-Lite](ahb/) · [DMA](dma/) · [中断](interrupts/) · [65 路认领](irq_scale/) · [MCU](mcu/) | `--matrix` |
| 处理器与网络 | [RV32I](rv32/) · [片上网络](noc/) · [以太网帧](mac_frames/) | `--matrix` |
| 加速器 | [卷积阵列](conv/xdl.toml) · [寄存器控制](n4a/) · [DMA 供数](n4b/) | 仅卷积阵列加 `--matrix` |
| 并行计算 | [脉动阵列](tiny_tpu/) · [八路 INT8 点积与访存](n5/) | `--matrix --events` |
| 乘法与时钟 | [单拍 Booth](stage53logic/) · [三级压缩树](stage52pipe/) · [寄存器与时钟](stage9b/xdl.toml) · [PLL](stage54pll/) | `--matrix` |
| 流水状态 | [寄存器绑定](stage58/xdl.toml) · [两级乘法](stage59/) · [可变深度](stage62mul/) · [帧标签](stage62flow/FrameTags.xdl) · [历史滤波](stage62history/Filter.xdl) | `--matrix --events` |
| 原语与引脚 | [多路绑定](stage54bind/) · [自定义位序](stage54local/xdl.toml) · [其他厂商](stage54other/xdl.toml) | 无 |
| 时序与映射 | [双时钟预算](stage63/) · [两档路径裕量](targets/) · [DSP 映射回放](stage60/) | 见各目录 |

## 从一条指令到串口输出

```sh
xdl project examples/rv32/xdl.toml --config pipe
xdl project examples/r7/xdl.toml
xdl project examples/r8/system.toml --events
```

先看[流水核](rv32/)如何丢弃错误路径的响应，再看[缓存](r7/)何时写回。最后运行带固件的 [R8 整机](r8/)：第 9,578 个事件 `done` 已置位，串口还在发送第一帧。继续到第 12,485 个事件，检查完整的 `52 38 0a`（`R8\n`）和最后一位空闲电平。
