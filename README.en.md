<h1 align="center">Xumi</h1>

<p align="center">
  <a href="README.md">简体中文</a> ·
  <a href="README.zh-TW.md">繁體中文</a> ·
  <strong>English</strong>
</p>

<p align="center">
  <strong>A standalone hardware description language for parameterized circuits</strong><br>
  Hardware that engineers can read and AI agents can quickly build, edit, verify and optimize.
</p>

<p align="center">
  <a href="https://github.com/DreamZora/xumi"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/badges/mark-github-dark.svg"><img
    src="https://raw.githubusercontent.com/primer/octicons/29e4a4b83fd280f6bb05ac903e5ea36aa80001b7/icons/mark-github-16.svg" width="20" height="20" align="middle" alt="GitHub"></picture></a>&nbsp;&nbsp;
  <a href="https://github.com/DreamZora/xumi/releases"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/badges/tag-dark.svg"><img
    src="https://raw.githubusercontent.com/primer/octicons/29e4a4b83fd280f6bb05ac903e5ea36aa80001b7/icons/tag-16.svg" width="20" height="20" align="middle" alt="Releases"></picture></a>&nbsp;&nbsp;
  <a href="https://github.com/DreamZora/xumi/issues"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/badges/issue-opened-dark.svg"><img
    src="https://raw.githubusercontent.com/primer/octicons/29e4a4b83fd280f6bb05ac903e5ea36aa80001b7/icons/issue-opened-16.svg" width="20" height="20" align="middle" alt="Issues"></picture></a>&nbsp;&nbsp;
  <a href="https://github.com/DreamZora/xumi/actions/workflows/ci.yml"><img src="https://github.com/DreamZora/xumi/actions/workflows/ci.yml/badge.svg?branch=main" align="middle" alt="CI"></a>
</p>

<p align="center">
  <a href="#run-blink">Blink</a> ·
  <a href="#comparison">Benchmarks</a> ·
  <a href="docs/syntax.md">Syntax</a> ·
  <a href="stdlib/README.md">Standard library</a> ·
  <a href="examples/">Examples</a> ·
  <a href="integrations/xmake/README.md">Xmake</a> ·
  <a href="docs/xumi-migration.md">Migration</a> ·
  <a href="docs/roadmap.md">Roadmap</a>
</p>

<a name="run-blink"></a>

## Blink · 50 MHz → 2 Hz

![After reset the LED turns on at 250 and 750 ms and off at 500 and 1000 ms](examples/blink/cycle.svg)

The [LED](examples/blink/compare/Blink.xum) toggles every **12,500,000** rising edges: 250 ms on, 250 ms off.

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

At [compile time](docs/syntax.md#编译期运算), `/` requires exact division and the built-in `$uint_bits` sizes the counter at **24 bits**. No hardware divider is generated.

<a name="hardware-diff"></a>

Build `xumi` from the repository root, then generate RTL and netlists and run simulations [without Scala or Python](docs/python-independence.md):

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

The [12 Hz test](examples/blink/cycle.jsonl) turns the LED on at cycle 4 and off at cycle 7. [Switching to 1 Hz](docs/stage-113.md) adds **one counter bit**.

**The same circuit in three other HDLs**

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

[Source](examples/blink/compare/Blink.sv)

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

[Source](examples/blink/compare/Chisel.scala)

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

[Source](examples/blink/compare/SpinalHDL.scala)

</details>

<a name="comparison"></a>

## Four HDLs compared

### When does a missing `last` field surface?

![Before emitting RTL, Xumi reported a missing field and SpinalHDL an unassigned register. Chisel and Veryl emitted RTL; simulation first found last at 0 instead of 1 at step 45.](docs/measurements/hdl-2026-12-30/xumi-language.en.svg)

We omitted the end-of-frame flag on input A of the [dual-clock recorder](experiments/stage136/README.md). To [inject the fault](experiments/stage136/faults.py#L82-L89) in both Scala designs, we first split their whole-record connections into field assignments.

### Iteration time from parameter change to verified output

Median of 101 changes to a [9-bit MAC](experiments/stage94/README.md). Left: SV generation. Right: generation, Icarus compilation and 256 test steps. Xumi V1 and JVM sessions stay open; each CLI run starts a new process.

![Resident Xumi: 0.248 ms to SV, 8.966 ms to verified output. Resident SpinalHDL and Chisel: 14.394 and 21.410 ms total. Fresh Xumi and Veryl CLI: 10.354 and 15.732 ms total.](docs/measurements/hdl-2026-12-30/xumi-mac.svg)

Total time for a [5-bit MAC](docs/measurements/hdl-2026-12-30/warm.csv) over 256 steps and a [dual-clock recorder](docs/measurements/hdl-2026-12-30/recorder.csv) over 3,120 steps after switching back to a 6-bit tag. Medians of 101 and 11 runs, respectively.

![5-bit MAC / dual-clock recorder (ms): resident Xumi 8.628 / 25.249, SpinalHDL 13.645 / 44.058, Chisel 21.131 / 51.139, Xumi CLI 9.944 / 26.396, Veryl CLI 15.627 / 35.927.](docs/measurements/hdl-2026-12-30/xumi-workloads.svg)

### Cold builds, first requests and peak memory

[Cold starts](docs/measurements/hdl-2026-12-30/edits.csv): medians of seven runs on a log scale. Build, operand swap, port rename and repair include verification. Diagnostic stops at the first undefined-name error. Scala recompiles each time.

![Cold runs (build / swap / rename / diagnostic / repair, ms): Xumi 10.869 / 10.587 / 10.807 / 3.526 / 10.916; Veryl 16.052 / 16.298 / 16.117 / 7.889 / 16.519; SpinalHDL 2439.354 / 2425.987 / 2554.429 / 1198.863 / 2488.262; Chisel 2529.648 / 2535.706 / 2547.176 / 1238.122 / 2552.429.](docs/measurements/hdl-2026-12-30/xumi-cold.svg)

[First request](docs/measurements/hdl-2026-12-30/warm.csv) includes verification, measured once per resident process. Fresh CLI runs have no resident request (—). Peak RSS covers SV generation during parameter changes.

![First resident request (ms): Xumi 8.931, SpinalHDL 554.512, Chisel 476.660. Peak RSS (MiB): 8.14, 182.26 and 168.23 respectively; Xumi CLI 7.50, Veryl CLI 24.08.](docs/measurements/hdl-2026-12-30/xumi-session.svg)

### Five-way arbitration: area and timing

The [Xumi library](experiments/hdl_stream/README.md) (std) used one fewer logic cell than the [handwritten design](experiments/stage94/xumi/arb.xum) (base). Comparing the worst of three routing seeds, SpinalHDL had the shortest same-clock setup path.

![Five-way arbitration: Xumi library 33 LC and 10.539 ns, handwritten Xumi 34 LC and 11.869 ns, Chisel 38 LC and 8.859 ns, Veryl 43 LC and 11.680 ns, SpinalHDL 46 LC and 8.320 ns.](docs/measurements/hdl-2026-12-30/xumi-arbiter.svg)

[Full report and raw data · 2026-12-30](docs/hdl-comparison-2026-12-30.md) · pre-rename 1.0.1 dev (`abe0b15f`) · Chisel 7.17.0 · SpinalHDL 1.15.1 · Veryl 0.23.0

[Alpha · Four-language edit study](docs/hdl-comparison-alpha-172.md)

## Explore Xumi

[Swapped bits](experiments/hdl_history/README.md) corrupt the output in cycle 4. `xumi diff` reveals the state change in cycle 2. [`xumi trace`](docs/stage-161.md) follows it back to the write.

[Clocks and resets](docs/clocking.md) · [Memory and CDC](docs/storage.md) · [Streams](stdlib/README.md#传递带类型的数据) · [Projects](docs/stage-153.md)<br>
[Static LLVM ORC](docs/stage-7d3.md#静态单文件构建) · [External RTL](docs/stage-133.md) · [Editor](docs/stage-162.md) · [Xumi skill](.agents/skills/xumi/SKILL.md)

---

[Legacy 0.1.0 Alpha 1 · Linux x86-64](docs/0.1.0-alpha.md) · [Fixed RTL bundles](docs/stage-170.md) · [Parameterized SV](docs/stage-171.md) · [Migrate older projects](docs/stage-103-delivery-upgrade.md)

Xumi sources: [NCRL 1.0 Draft 12](LICENSE) (source-available) · [Scope and third-party notices](RIGHTS.md) · [Modifications and compiler output](docs/licensing/README.md)
