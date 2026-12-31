<h1 align="center">Xumi</h1>

<p align="center">
  <strong>简体中文</strong> ·
  <a href="README.zh-TW.md">繁體中文</a> ·
  <a href="README.en.md">English</a>
</p>

<p align="center">
  <strong>独立的参数化硬件描述语言</strong><br>
  让工程师读懂硬件行为，让 AI 快速构造、修改、验证和优化电路。
</p>

<p align="center">
  <a href="https://github.com/DreamZora/xumi"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/badges/mark-github-dark.svg"><img
    src="https://raw.githubusercontent.com/primer/octicons/29e4a4b83fd280f6bb05ac903e5ea36aa80001b7/icons/mark-github-16.svg" width="20" height="20" align="middle" alt="GitHub"></picture></a>&nbsp;&nbsp;
  <a href="https://github.com/DreamZora/xumi/releases"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/badges/tag-dark.svg"><img
    src="https://raw.githubusercontent.com/primer/octicons/29e4a4b83fd280f6bb05ac903e5ea36aa80001b7/icons/tag-16.svg" width="20" height="20" align="middle" alt="发行版"></picture></a>&nbsp;&nbsp;
  <a href="https://github.com/DreamZora/xumi/issues"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/badges/issue-opened-dark.svg"><img
    src="https://raw.githubusercontent.com/primer/octicons/29e4a4b83fd280f6bb05ac903e5ea36aa80001b7/icons/issue-opened-16.svg" width="20" height="20" align="middle" alt="议题"></picture></a>&nbsp;&nbsp;
  <a href="https://github.com/DreamZora/xumi/actions/workflows/ci.yml"><img src="https://github.com/DreamZora/xumi/actions/workflows/ci.yml/badge.svg?branch=main" align="middle" alt="CI"></a>
</p>

<p align="center">
  <a href="#run-blink">点灯</a> ·
  <a href="#comparison">实测</a> ·
  <a href="docs/syntax.md">语法</a> ·
  <a href="stdlib/README.md">标准库</a> ·
  <a href="examples/">示例</a> ·
  <a href="integrations/xmake/README.md">Xmake</a> ·
  <a href="docs/xumi-migration.md">改名迁移</a> ·
  <a href="docs/roadmap.md">路线图</a>
</p>

<a name="run-blink"></a>

## Blink · 50 MHz → 2 Hz

![复位释放后，LED 在 250 ms 和 750 ms 点亮，在 500 ms 和 1000 ms 熄灭](examples/blink/cycle.svg)

[LED](examples/blink/compare/Blink.xum) 每 **12,500,000** 个上升沿翻转一次，亮、灭各 250 ms。

<a name="blink-xumi"></a>

```xumi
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

`/` 精确整除，内建函数 [`$uint_bits`](docs/syntax.md#编译期运算) 算出计数器位宽为 **24 位**。两者都在编译期求值，不生成硬件除法器。

<a name="hardware-diff"></a>

在仓库根目录构建 `xumi`，导出 RTL 和网表并仿真，[无需 Scala 或 Python](docs/python-independence.md)：

```sh
cargo build --release --locked --bin xumi
f=examples/blink/compare/Blink.xum
target/release/xumi "$f" --emit sv    -o target/Blink.sv
target/release/xumi "$f" --emit v     -o target/Blink.v
target/release/xumi "$f" --emit rtlil -o target/Blink.il
target/release/xumi "$f" --emit gates -o target/Blink.gates.il
target/release/xumi "$f" -P CLK_HZ=12 --sim examples/blink/cycle.jsonl
target/release/xumi diff "$f" "$f" --new -P BLINK_HZ=1
```

[12 Hz 短测](examples/blink/cycle.jsonl)：第 4 拍亮，第 7 拍灭。[闪烁频率减半](docs/stage-113.md)：计数器从 24 位增至 25 位。

**同一电路的另外三种写法**

<details>
<summary><a name="blink-systemverilog"></a><strong>SystemVerilog</strong></summary>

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

[源文件](examples/blink/compare/Blink.sv)

</details>

<details>
<summary><a name="blink-chisel"></a><strong>Chisel</strong></summary>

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

[源文件](examples/blink/compare/Chisel.scala)

</details>

<details>
<summary><a name="blink-spinalhdl"></a><strong>SpinalHDL</strong></summary>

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

[源文件](examples/blink/compare/SpinalHDL.scala)

</details>

<a name="comparison"></a>

## 四种 HDL 实测

### 漏接 `last`，什么时候能发现？

![Xumi 和 SpinalHDL 在生成 RTL 前分别报字段缺失、寄存器未赋值；Chisel 和 Veryl 生成了 RTL，仿真第 45 步才发现 last 应为 1、实际为 0。](docs/measurements/hdl-2026-12-30/xumi-language.svg)

在[双时钟记录器](experiments/stage136/README.md)中故意漏接 A 路的帧尾标志。两份 Scala 实现原本整组连接，[注错时](experiments/stage136/faults.py#L82-L89)先拆成逐字段赋值。

### 迭代性能：从改参到验证通过

[9 位乘加器](experiments/stage94/README.md)，101 次改参的中位数。左列是生成 SV 的时间，右列包含生成、Icarus 编译和 256 步验证。Xumi V1 和 JVM 常驻，CLI 每次重启。

![Xumi 常驻生成 SV 用 0.248 ms，验完共 8.966 ms。常驻 SpinalHDL、Chisel 验完为 14.394、21.410 ms；重启 CLI 时 Xumi、Veryl 为 10.354、15.732 ms。](docs/measurements/hdl-2026-12-30/xumi-mac.svg)

[5 位乘加器](docs/measurements/hdl-2026-12-30/warm.csv)验 256 步，[双时钟记录器](docs/measurements/hdl-2026-12-30/recorder.csv)改回 6 位标签后验 3,120 步。两列分别取 101 次、11 次中位数，均为总耗时。

![5 位乘加 / 双钟记录器（ms）：Xumi 常驻 8.628 / 25.249，SpinalHDL 13.645 / 44.058，Chisel 21.131 / 51.139，Xumi CLI 9.944 / 26.396，Veryl CLI 15.627 / 35.927。](docs/measurements/hdl-2026-12-30/xumi-workloads.svg)

### 冷启动、常驻首次请求与峰值内存

[冷启动](docs/measurements/hdl-2026-12-30/edits.csv)取 7 轮中位数，横轴为对数刻度。构建、交换乘数、端口改名和修复均计到验证通过；诊断只计到首次报出未定义变量。Scala 每轮重新编译。

![冷启动（ms），依图中行序： Xumi 10.869 / 10.587 / 10.807 / 3.526 / 10.916；Veryl 16.052 / 16.298 / 16.117 / 7.889 / 16.519；SpinalHDL 2439.354 / 2425.987 / 2554.429 / 1198.863 / 2488.262；Chisel 2529.648 / 2535.706 / 2547.176 / 1238.122 / 2552.429。](docs/measurements/hdl-2026-12-30/xumi-cold.svg)

[常驻首次请求](docs/measurements/hdl-2026-12-30/warm.csv)计到验证通过，只测一次。CLI 每次重启，不适用（—）。右列为改参生成 SV 时的峰值内存。

![常驻首次请求（ms）：Xumi 8.931，SpinalHDL 554.512，Chisel 476.660。峰值 RSS（MiB）依次为 8.14、182.26、168.23；Xumi CLI 7.50，Veryl CLI 24.08。](docs/measurements/hdl-2026-12-30/xumi-session.svg)

### 五路仲裁：面积与时序

[Xumi 标准库版](experiments/hdl_stream/README.md)（std）比[手写版](experiments/stage94/xumi/arb.xum)（base）少用 1 个逻辑单元。按三个布线种子的最差值比较，SpinalHDL 的同域建立路径最短。

![五路仲裁：Xumi 标准库版 33 LC、10.539 ns，手写版 34 LC、11.869 ns；Chisel 38 LC、8.859 ns；Veryl 43 LC、11.680 ns；SpinalHDL 46 LC、8.320 ns。](docs/measurements/hdl-2026-12-30/xumi-arbiter.svg)

[完整报告与原始数据 · 2026-12-30](docs/hdl-comparison-2026-12-30.md) · 更名前的 1.0.1 开发版 (`abe0b15f`) · Chisel 7.17.0 · SpinalHDL 1.15.1 · Veryl 0.23.0

[Alpha · 四语独立修改](docs/hdl-comparison-alpha-172.md)

## 继续探索

[同宽错接示例](experiments/hdl_history/README.md)：输出第 4 拍才出错，`xumi diff` 在第 2 拍就能查到状态差异。用 [`xumi trace`](docs/stage-161.md) 追到写入源头。

[时钟与复位](docs/clocking.md) · [存储与跨域](docs/storage.md) · [流式接口](stdlib/README.md#传递带类型的数据) · [多文件工程](docs/stage-153.md)<br>
[静态 LLVM ORC](docs/stage-7d3.md#静态单文件构建) · [外部 RTL](docs/stage-133.md) · [编辑器](docs/stage-162.md) · [Xumi 技能](.agents/skills/xumi/SKILL.md)

---

[Xumi 0.1.0 Alpha 1 · Linux x86-64](docs/0.1.0-alpha.md) · [固定 RTL 包](docs/stage-170.md) · [可改参 SV](docs/stage-171.md) · [旧版迁移](docs/stage-103-delivery-upgrade.md)

Xumi 自有材料采用 [NCRL 1.0 Draft 12](LICENSE)（源码可用） · [中文译本](LICENSE.zh-CN.md) · [许可范围](RIGHTS.md) · [修改版与编译产物](docs/licensing/README.md)
