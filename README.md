<h1 align="center">XDL</h1>

<p align="center">
  <strong>简体中文</strong> ·
  <a href="README.zh-TW.md">繁體中文</a> ·
  <a href="README.en.md">English</a>
</p>

<p align="center">
  <strong>XDL 是一门独立的参数化硬件描述语言。</strong><br>
  一个 <code>xdl</code> 程序就能检查设计、运行仿真，直接生成可综合的 RTL 或通用门级网表。
</p>

<p align="center">
  <a href="https://github.com/DreamZora/xdl"><img src="docs/badges/github.svg" height="24" alt="GitHub 仓库"></a>
  <a href="https://github.com/DreamZora/xdl/releases/tag/v1.0.1"><img src="docs/badges/release.svg" height="24" alt="发行版 v1.0.1"></a>
  <a href="https://github.com/DreamZora/xdl/issues"><img src="docs/badges/issues.svg" height="24" alt="问题反馈"></a>
</p>

<p align="center">
  <a href="#run-blink">编译与仿真</a> ·
  <a href="#hardware-diff">硬件差异</a> ·
  <a href="#comparison">同题实测</a> ·
  <a href="docs/syntax.md">语法</a> ·
  <a href="stdlib/README.md">标准库</a> ·
  <a href="examples/">示例</a> ·
  <a href="docs/roadmap.md">路线图</a> ·
  <a href="docs/1.0.1.md">安装指南</a>
</p>

## 为什么做 XDL

XDL 的目标是**让工程师能直接读懂硬件行为，让 AI 能以低成本构造、修改、验证和优化电路**。哪怕只改了 LED 的闪烁频率，也要能回答：**它在哪一拍翻转？生成的 RTL 对应哪一行源码？**

XDL 借鉴了 [Chisel 和 SpinalHDL](docs/hdl-lessons.md) 用参数描述一族电路的思路，让设计者直接在 HDL 里写明位宽、时钟边沿和状态更新。编译和仿真共用一份硬件模型。改完一行，可以立即重放相同的输入，找到第一个与预期不符的信号，再沿着源码位置查回去。

## Blink：同一盏灯，四种写法

把 **50 MHz** 的输入时钟分频，让 LED 以 **2 Hz** 闪烁。一个亮灭周期是 25,000,000 拍，亮、灭各 250 ms。因此每隔 **12,500,000** 拍就要翻转一次。

![复位释放后，LED 在 250 ms 和 750 ms 点亮，在 500 ms 和 1000 ms 熄灭](examples/blink/cycle.svg)

这四个实现都在上升沿触发，采用高电平有效的同步复位。用 50 MHz 输入逐拍仿真，解除复位后都在第 **12,500,000** 拍点亮，第 **25,000,000** 拍熄灭。

| 语言 | 计数器位宽 | 翻转或保持 |
| :---: | --- | --- |
| [XDL](#blink-xdl) | `$uint_bits(HALF - 1)` | `next lit = tick ? !lit : lit` |
| [SystemVerilog](#blink-systemverilog) | `HALF > 1 ? $clog2(HALF) : 1` | `if (tick) lit <= !lit;` |
| [Chisel](#blink-chisel) | `log2Ceil(half).max(1)` | `when(tick) { lit := !lit }` |
| [SpinalHDL](#blink-spinalhdl) | `log2Up(half).max(1)` | `when(tick) { lit := !lit }` |

当 `tick` 为假时，后三种写法依靠寄存器保持原值。XDL 把翻转和保持都写在同一条 `next` 方程中。

<h3 align="center"><a name="blink-xdl" href="examples/blink/compare/Blink.xdl">XDL</a></h3>

**`/`、`$uint_bits` 都在编译期求值，不会生成硬件除法器。** `/` 要求整除，`$uint_bits` 求表示一个非负整数所需的最小位宽。这里 `HALF` 是 12,500,000，计数器需要 24 位。

```xdl
module Blink[CLK_HZ: pos = 50_000_000, BLINK_HZ: pos = 2](
    in clk: clock, in rst: bit, out led: bit
) {
    const HALF = CLK_HZ / (2 * BLINK_HZ)

    sync rising(clk) reset high(rst) {
        reg count: uint[$uint_bits(HALF - 1)] = 0
        reg lit: bit = 0
        let tick = count == HALF - 1

        next count = tick ? 0 : count +% 1
        next lit = tick ? !lit : lit
        drive led = lit
    }
}
```

`$` 前缀区分[编译期内建函数](docs/syntax.md#编译期运算)和用户函数。比如 `$floor_div(13, 4)` 得 3，`$ceil_div(13, 4)` 得 4。Blink 要求频率准确，所以用 `/`，不取整。

`tick` 是翻转条件，整个电路只有 `clk` 一个时钟。两个 `next` 都读取上升沿前的值，在同一个沿更新寄存器。`drive` 把 `lit` 的当前值接到引脚，不再多等一拍。

<h3 align="center"><a name="blink-systemverilog" href="examples/blink/compare/Blink.sv">SystemVerilog</a></h3>

```systemverilog
module Blink #(
    parameter int CLK_HZ = 50_000_000, BLINK_HZ = 2
) (
    input logic clk, rst, output logic led
);
    localparam int DIVISOR = 2 * BLINK_HZ;
    localparam int HALF = CLK_HZ / DIVISOR;
    localparam int WIDTH = HALF > 1 ? $clog2(HALF) : 1;

    if (BLINK_HZ <= 0 || BLINK_HZ > CLK_HZ / 2 || CLK_HZ % DIVISOR != 0)
        initial $fatal(1, "Expected a positive, exact divider");

    logic [WIDTH-1:0] count;
    logic lit;
    wire tick = count == WIDTH'(HALF - 1);

    always_ff @(posedge clk) begin
        if (rst) begin
            count <= '0;
            lit <= 1'b0;
        end else begin
            count <= tick ? '0 : count + 1'b1;
            if (tick) lit <= !lit;
        end
    end
    assign led = lit;
endmodule
```

<h3 align="center"><a name="blink-chisel" href="examples/blink/compare/Chisel.scala">Chisel</a></h3>

```scala
import chisel3._
import chisel3.util.log2Ceil

class Blink(clkHz: Int = 50000000, blinkHz: Int = 2) extends RawModule {
  require(clkHz > 0 && blinkHz > 0 && clkHz % (2L * blinkHz) == 0)
  val half = clkHz / (2 * blinkHz)
  val clk = IO(Input(Clock()))
  val rst = IO(Input(Bool()))
  val led = IO(Output(Bool()))

  withClockAndReset(clk, rst) {
    val count = RegInit(0.U(log2Ceil(half).max(1).W))
    val lit = RegInit(false.B)
    val tick = count === (half - 1).U
    count := Mux(tick, 0.U, count + 1.U)
    when(tick) { lit := !lit }
    led := lit
  }
}
```

<h3 align="center"><a name="blink-spinalhdl" href="examples/blink/compare/SpinalHDL.scala">SpinalHDL</a></h3>

```scala
import spinal.core._

class Blink(clkHz: Int = 50000000, blinkHz: Int = 2) extends Component {
  require(clkHz > 0 && blinkHz > 0 && clkHz % (2L * blinkHz) == 0)
  val half = clkHz / (2 * blinkHz)
  val clk, rst = in Bool()
  val led = out Bool()
  val domain = ClockDomain(clk, rst, config = ClockDomainConfig(resetKind = SYNC))

  val logic = new ClockingArea(domain) {
    val count = Reg(UInt(log2Up(half).max(1) bits)) init 0
    val lit = Reg(Bool()) init False
    val tick = count === half - 1
    count := Mux(tick, U(0), count + 1)
    when(tick) { lit := !lit }
    led := lit
  }
}
```

<a name="run-blink"></a>

## 生成 RTL 与网表

在仓库根目录用 Rust 和 Cargo 构建。编译、仿真、[工程管理和编辑器服务](docs/python-independence.md)都由同一个 `xdl` 提供，无需 Scala 或 Python。只有选择综合、形式求解或物理实现等外部流程时，才需提供对应的工具。

以下命令使用当前源码构建的开发版。示例默认就是 50 MHz 输入、2 Hz 输出。

```sh
cargo build --release --locked --bin xdl
target/release/xdl examples/blink/compare/Blink.xdl --emit sv
```

生成的 SystemVerilog 用 `count == 24'd12499999` 判断何时翻转 LED。翻转逻辑旁的 `// xdl:12:25` 指向[原文件第 12 行](examples/blink/compare/Blink.xdl#L12)第 25 列。

```systemverilog
lit <= (tick ? (!lit) : lit);  // xdl:12:25
```

换用 `--emit v` 输出 Verilog-2001，`--emit rtlil` 输出字级 RTLIL，`--emit gates` 输出通用门级 RTLIL。需要推断块 RAM 时，选 RTL 或字级 RTLIL，门级输出会把存储器[展开成触发器和逻辑门](docs/stage-101-devices.md)。

Linux x86-64 上如需 JIT 加速，可[把 LLVM ORC 静态链接进 `xdl`](docs/stage-7d3.md#静态单文件构建)。运行时加 `--engine orc`，目标机器无需安装 LLVM。开发版的[512 位跨时钟 FIFO](experiments/stage143fifo/README.md)直接传递整帧，解释器和 ORC 都不要求拆分总线。

### 不用板卡，跑完一次亮灭

```sh
target/release/xdl examples/blink/compare/Blink.xdl \
  -P CLK_HZ=12 --sim examples/blink/cycle.jsonl
```

快速仿真只把输入时钟参数缩到 12 Hz，闪烁频率仍是 2 Hz。现在每 3 拍翻转一次。[七拍测试](examples/blink/cycle.jsonl)的第 1 拍同步复位，第 4 拍亮，第 7 拍灭。最后一行应显示 `"checked":7` 和 `"status":"ok"`。

把短测里的 `12` 换成 `13` 试试。半周期需要 3.25 拍，编译器会在[第 4 行的除号](examples/blink/compare/Blink.xdl#L4)报 `E_DIV`，避免悄悄改变闪烁频率。

<a name="hardware-diff"></a>

### 闪烁频率减半，硬件会变大吗？

保持 50 MHz 输入，把闪烁频率从 2 Hz 改成 1 Hz。用同一个文件比较两组参数：

```sh
f=examples/blink/compare/Blink.xdl
target/release/xdl diff "$f" "$f" --new -P BLINK_HZ=1
```

报告显示 `register_bits: 25 -> 26 (+1)`。半周期从 12,500,000 拍变为 25,000,000 拍，`count` 从 24 位增到 25 位，`lit` 仍是 1 位。这是逻辑寄存器位数，实际器件占用要看综合与布局。

用 [`xdl diff old.xdl new.xdl`](docs/stage-113.md) 比较两个工程，加 `--json` 供脚本读取。[多文件采样例](examples/sampling/README.md)把数组、载荷泛型、编译期列表和 `connect` 放在一起：只改一个叶模块，寄存器从 28 位减至 6 位，综合后的最长组合路径多一级。

加 `--sim` 可以[比较同一组激励](docs/stage-128.md)。在写端口示例中，改错一处同宽接线，第 2 拍内部状态就变了，第 6 拍才真正写错，最后一次读回却相同。再加 [综合预算、等价或布线检查](docs/stage-136.md#同一次改动的五类证据)，就能分别查看功能和硬件代价。

<a name="comparison"></a>

## 四种 HDL 实测：修改、验证与硬件代价

[2026-12-30 横评与原始数据](docs/hdl-comparison-2026-12-30.md)：XDL 1.0.1 开发版（`abe0b15f`）、Chisel 7.17.0、SpinalHDL 1.15.1、Veryl 0.23.0。计时固定在两个物理核心上，未独占机器。

### 改一次参数，要等多久？

把[定点乘加器](experiments/stage94/README.md)从 5 位切回 **9 位、两级流水**，XDL 常驻会话用 **0.248 ms** 生成 SystemVerilog（SV），到验证通过共 **8.966 ms**（P95 为 10.157 ms）。大部分时间花在生成 SV 之后。

两列时间均为 9 位配置的中位数。总耗时包括生成 SV、用 Icarus 编译和跑完同一套 256 步测试。

| 场景 | 语言 | 生成 SV（ms） | 验证总耗时（ms） | 生成峰值 RSS（MiB） |
| --- | --- | ---: | ---: | ---: |
| 常驻进程改参 | XDL | 0.248 | 8.966 | 8.14 |
| 常驻进程改参 | Chisel | 12.395 | 21.410 | 168.23 |
| 常驻进程改参 | SpinalHDL | 4.654 | 14.394 | 182.26 |
| 重启 CLI 改参 | XDL | 1.766 | 10.354 | 7.50 |
| 重启 CLI 改参 | Veryl | 7.402 | 15.732 | 24.08 |
| 冷启动全量构建 | XDL | 1.942 | 10.869 | 7.27 |
| 冷启动全量构建 | Chisel | 2520.711 | 2529.648 | 270.51 |
| 冷启动全量构建 | SpinalHDL | 2429.547 | 2439.354 | 264.91 |
| 冷启动全量构建 | Veryl | 7.750 | 16.052 | 24.20 |

- [改参](docs/measurements/hdl-2026-12-30/warm.csv)：预热后交替测试 5 位与 9 位，各 101 轮。常驻组复用 XDL 的 `--session-v1` 或预编译的 Scala 类和常驻 JVM，Chisel 每次仍调用 firtool。Veryl 只测了重启 CLI，适合与同组的 XDL 比较。
- [冷启动](docs/measurements/hdl-2026-12-30/edits.csv)：依赖已安装，7 轮均启动新进程，Scala 每轮从空类目录重新编译。
- **内存**：取生成阶段各进程的最高峰值，不含仿真器。常驻进程从启动起统计。

<details>
<summary>首次请求、源码编辑、错误诊断与修复后验证</summary>

常驻进程启动后，首次请求 9 位配置到验完的耗时为 XDL 8.931 ms、Chisel 476.660 ms、SpinalHDL 554.512 ms。每项只有一次，不计入热改参中位数。

以下编辑各做 7 轮冷启动测试。未定义变量一项计到首次指出变量名，其余计到验完 256 步。

| 操作（中位数，ms） | XDL | Chisel | SpinalHDL | Veryl |
| --- | ---: | ---: | ---: | ---: |
| 交换乘数顺序 | 10.587 | 2535.706 | 2425.987 | 16.298 |
| 端口改名 | 10.807 | 2547.176 | 2554.429 | 16.117 |
| 未定义变量首次诊断 | 3.526 | 1238.122 | 1198.863 | 7.889 |
| 修复后重新验证 | 10.916 | 2552.429 | 2488.262 | 16.519 |

</details>

换成[双时钟记录器](experiments/stage136/README.md)，Veryl CLI 反而比两份常驻 JVM 实现更快。标签改回 6 位并验完 3,120 步，[11 轮的中位耗时](docs/measurements/hdl-2026-12-30/recorder.csv)为 XDL 常驻 25.249 ms、XDL CLI 26.396 ms、Veryl CLI 35.927 ms、SpinalHDL 常驻 44.058 ms、Chisel 常驻 51.139 ms。

### 标志位放反了，哪一拍能发现？

在[三级采样电路](experiments/hdl_history/README.md)中，13 位数据和 1 位 `valid` 无论怎么拼接都是 14 位。故意把 `valid` 从最低位移到最高位，四种实现都能编译。采入 `valid=1, data=0` 后，第 4 拍的输出却都是 `8192`，而非预期的 `1`。

用 `xdl diff` 加 `--sim` 和 `--state slots` 重放两版，**第 2 拍**就能看到寄存器写入了不同的值。再用 `xdl trace` 回查第 4 拍的输出位 13，发现它来自 `valid`，而不是[原来的 `data`](experiments/hdl_history/Trial.xdl#L11)。

交付同一电路时，Veryl 保留了 SV 参数，下游只改实例参数就能换位宽、级数和标志位置。本次 XDL、Chisel 和 SpinalHDL 导出的 SV 已按给定配置展开。

### 面积更小，时序也更好吗？

在 iCE40 HX8K 上，[五路轮询仲裁器](experiments/hdl_stream/README.md)只比较授权信号。XDL 标准库版占用的逻辑单元（LC）最少，SpinalHDL 版的内部路径最短。

| 五路仲裁器 | 触发器位数 | LUT4 | LC | 最慢建立路径（ns） |
| --- | ---: | ---: | ---: | ---: |
| XDL [`std.stream.arbitrate`](stdlib/std/stream/arbitrate.xdl) | 5 | 28 | 33 | 10.539 |
| [XDL 手写版](experiments/stage94/xdl/arb.xdl) | 10 | 23 | 34 | 11.869 |
| Chisel | 8 | 30 | 38 | 8.859 |
| SpinalHDL | 7 | 41 | 46 | 8.320 |
| Veryl | 10 | 33 | 43 | 11.680 |

表中只统计同一时钟域内寄存器之间的建立时间，取三个布局布线种子中的最慢值。[双时钟记录器](docs/measurements/hdl-2026-12-30/dual-clock.json)的载荷从 8 位扩到 16 位时，四种实现都增加了 56 位触发器，XDL 版用满了 HX8K 的 8 个全局缓冲。

## 接下来做什么

- **传递带类型的数据**：用 [`std.stream`](docs/stage-126.md) 串起仲裁、单槽、FIFO、流水和广播。运行[九拍示例](examples/std/README.md#一条命令两个接收端)观察两个接收端分别确认。
- **接入已有工程**：用[外部 RTL 核对](docs/stage-133.md)验证现有 IP；用[寄存器表](docs/stage-131-regmap.md)同步生成 XDL、C/C++ 和 Rust 接口。
- **处理补码**：用 [`sint[W]`](docs/stage-104.md) 让乘积传到比较和端口时保留符号。看[位置读出](examples/std/README.md#一个位置两路独立读取)怎样把同一个修正值分别交付给两个接收端。
- **检查接线和时序行为**：用[来源检查](docs/stage-126-wiring.md)发现同宽错接，用[响应期限检查](docs/stage-127.md)重放反例。
- **改电路**：看[参数化加法器](examples/adder/next.xdl)、[时钟与复位](docs/clocking.md)、[存储与跨时钟传输](docs/storage.md)。
- **按类型算位宽**：用[签名常量、`const fn` 和 `$packed_width`](docs/compile-time.md)给[记录补齐到整字节](examples/compile_time/frame.xdl)。
- **检查接口与库**：看[具名采样帧](examples/sampling/typed/README.md)如何在编译时发现行列错接。用 [`xdl catalog check --catalog stdlib/catalog.toml`](docs/native-catalog.md) 直接核对公开签名。
- **传一组记录**：用[成组收发和跨域队列](examples/std/transport.xdl)跨时钟传递记录；[双钟记录器](docs/stage-137-recorder.md)展示了字段换序如何让手写切片读错。
- **组工程**：用 [`xdl project`](docs/stage-131-project.md) 构建测试。用 `--library-root` 指定[源码库](docs/logical-libraries.md)，用 `--extension` 指定[原语包](docs/stage-133-packages.md)，不从源码旁自动加载。
- **用 Codex 写电路**：调用 [`$xdl` 技能](.agents/skills/xdl/SKILL.md)，例如「`$xdl` 把 Blink 改成 5 Hz，先缩小参数验两个完整周期，再生成 50 MHz 输入的 SystemVerilog」。技能附带[八组可运行示例](.agents/skills/xdl/assets/)。
- **查当前版本的写法**：运行 [`xdl explain sync`](docs/stage-157.md) 取得带预期的完整电路。配置可用 [`nat` 表示零次展开、`bool` 表示开关](docs/stage-158-params.md)。
- **接入编辑器或 AI**：用 [`xdl editor edit` 或 LSP](docs/stage-162.md) 预览跨文件修改，调用 [`--session-v1`](docs/stage-159.md) 连续审阅草稿。
- **排查错误**：用 [`assist --review --compact`](docs/stage-160.md) 查首差，沿 [`trace`](docs/stage-161.md) 找到实际写入，用 [`mutants`](docs/stage-163.md) 检查哪些错误能逃过现有测试。
- **查看实测**：[编译与仿真性能](docs/stage-111.md) · [合并版冷热等待](docs/stage-156.md#合并后实际等待) · [三类整机复测](docs/stage-112-systems.md)。

## 版本与使用范围

新语法需要当前源码构建的 `xdl`。[私有发行版 1.0.1](docs/1.0.1.md) 提供 Linux x86-64 静态程序，使用 [`exact_div` 和 `bits` 的旧写法](examples/blink/next.xdl)，包内附五拍短测。开发版的标准库组件已改用小写命名，升级时请按[迁移指南](docs/stage-103-delivery-upgrade.md)一起更新调用方、库根和锁文件。

XDL 项目自有材料保留所有权利，仅供现有私有仓库成员内部使用。详见[使用范围与第三方声明](RIGHTS.md)。
