<h1 align="center">XDL</h1>

<p align="center">
  <a href="README.md">简体中文</a> ·
  <a href="README.zh-TW.md">繁體中文</a> ·
  <strong>English</strong>
</p>

<p align="center">
  <strong>XDL is a standalone hardware description language for parameterized circuits.</strong><br>
  One executable, <code>xdl</code>, checks and simulates your design and emits synthesizable RTL or a generic gate-level netlist.
</p>

<p align="center">
  <a href="https://github.com/DreamZora/xdl"><img src="docs/badges/github.svg" height="24" alt="GitHub repository"></a>
  <a href="https://github.com/DreamZora/xdl/releases/tag/v1.0.1"><img src="docs/badges/release.svg" height="24" alt="Release v1.0.1"></a>
  <a href="https://github.com/DreamZora/xdl/issues"><img src="docs/badges/issues.svg" height="24" alt="Report an issue"></a>
</p>

<p align="center">
  <a href="#run-blink">Build and simulate</a> ·
  <a href="#hardware-diff">Hardware diff</a> ·
  <a href="#comparison">Benchmarks</a> ·
  <a href="docs/syntax.md">Language reference</a> ·
  <a href="stdlib/README.md">Standard library</a> ·
  <a href="examples/">Examples</a> ·
  <a href="docs/roadmap.md">Roadmap</a> ·
  <a href="docs/1.0.1.md">Installation</a>
</p>

## Why XDL?

We designed XDL so **engineers can see how the hardware behaves by reading the source, and AI agents can build, modify, verify and optimize circuits at low cost**. Even a small change, like doubling an LED’s blink rate, raises two questions: **On which clock edge does the LED toggle? Which line of source produced that RTL?**

XDL borrows the idea of describing a family of circuits with parameters from [Chisel and SpinalHDL](docs/hdl-lessons.md). You specify widths, clock edges and state updates directly in the HDL. The compiler and simulator share one hardware model. After an edit, replay the same inputs, find the first signal that differs from what you expected, and trace it back to the source.

## Blink: one LED, four ways

Divide a **50 MHz** input clock to blink an LED at **2 Hz**. One full blink takes 25,000,000 cycles: 250 ms on and 250 ms off. The LED toggles every **12,500,000** rising edges.

![After reset the LED turns on at 250 and 750 ms and off at 500 and 1000 ms](examples/blink/cycle.svg)

All four designs use a rising-edge clock and an active-high synchronous reset. In simulation at 50 MHz, each turned the LED on at rising edge **12,500,000** after reset and off at edge **25,000,000**.

| Language | Counter width | Toggle or hold |
| :---: | --- | --- |
| [XDL](#blink-xdl) | `$uint_bits(HALF - 1)` | `next lit = tick ? !lit : lit` |
| [SystemVerilog](#blink-systemverilog) | `HALF > 1 ? $clog2(HALF) : 1` | `if (tick) lit <= !lit;` |
| [Chisel](#blink-chisel) | `log2Ceil(half).max(1)` | `when(tick) { lit := !lit }` |
| [SpinalHDL](#blink-spinalhdl) | `log2Up(half).max(1)` | `when(tick) { lit := !lit }` |

When `tick` is false, the last three examples rely on the register holding its value. XDL spells out both outcomes in a single `next` equation.

<h3 align="center"><a name="blink-xdl" href="examples/blink/compare/Blink.xdl">XDL</a></h3>

**XDL evaluates `/` and `$uint_bits` at compile time. No hardware divider is generated.** Division must be exact. `$uint_bits` gives the minimum width needed to represent a nonnegative integer. Here `HALF` is 12,500,000 and the counter needs 24 bits.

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

The `$` prefix distinguishes [compile-time built-ins](docs/syntax.md#编译期运算) from user functions. For example, `$floor_div(13, 4)` gives 3 and `$ceil_div(13, 4)` gives 4. Blink uses `/` because rounding would change the frequency.

`tick` tells the LED when to toggle. The only clock is `clk`. Both `next` equations read the values just before the rising edge, then update their registers together. `drive` connects the current value of `lit` to the output pin without adding another cycle.

<a name="run-blink"></a>

**Run Blink** from the repository root with Rust and Cargo:

```sh
cargo build --release --locked --bin xdl
f=examples/blink/compare/Blink.xdl
target/release/xdl "$f" --emit sv    -o target/Blink.sv
target/release/xdl "$f" --emit v     -o target/Blink.v
target/release/xdl "$f" --emit rtlil -o target/Blink.il
target/release/xdl "$f" --emit gates -o target/Blink.gates.il
target/release/xdl "$f" -P CLK_HZ=12 --sim examples/blink/cycle.jsonl
```

Only the [seven-cycle simulation](examples/blink/cycle.jsonl) uses a 12 Hz input. The LED turns on at cycle 4 and off at cycle 7.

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

<a name="hardware-diff"></a>

### Does a slower blink need more hardware?

```sh
f=examples/blink/compare/Blink.xdl
target/release/xdl diff "$f" "$f" --new -P BLINK_HZ=1
```

At 1 Hz instead of 2 Hz, [`xdl diff`](docs/stage-113.md) reports `register_bits: 25 -> 26 (+1)`. The counter needs one extra bit; the LED state still takes one.

<a name="comparison"></a>

## Four HDLs: editing, verification and hardware cost

The [2026-12-30 comparison and raw data](docs/hdl-comparison-2026-12-30.md) cover XDL 1.0.1 (development build `abe0b15f`), Chisel 7.17.0, SpinalHDL 1.15.1 and Veryl 0.23.0. We pinned the timing runs to two physical cores on a shared machine.

### How long does a parameter change take?

Switching the [fixed-point multiply–accumulate unit](experiments/stage94/README.md) from 5 bits back to **9 bits and two stages**, a resident XDL session produced SystemVerilog (SV) in **0.248 ms**. The full check took **8.966 ms** (P95: 10.157 ms). Most of the wait came after SV generation.

Both times are medians for the 9-bit configuration. The total includes generating SV, compiling it with Icarus and running the same 256-step testbench.

| Workflow | Language | SV ready (ms) | Total (ms) | Peak generation RSS (MiB) |
| --- | --- | ---: | ---: | ---: |
| Warm process | XDL | 0.248 | 8.966 | 8.14 |
| Warm process | Chisel | 12.395 | 21.410 | 168.23 |
| Warm process | SpinalHDL | 4.654 | 14.394 | 182.26 |
| Fresh CLI | XDL | 1.766 | 10.354 | 7.50 |
| Fresh CLI | Veryl | 7.402 | 15.732 | 24.08 |
| Cold build | XDL | 1.942 | 10.869 | 7.27 |
| Cold build | Chisel | 2520.711 | 2529.648 | 270.51 |
| Cold build | SpinalHDL | 2429.547 | 2439.354 | 264.91 |
| Cold build | Veryl | 7.750 | 16.052 | 24.20 |

- [Parameter changes](docs/measurements/hdl-2026-12-30/warm.csv) alternated between 5 and 9 bits, with 101 runs per configuration. Warm runs reused XDL’s `--session-v1` or precompiled Scala classes and a resident JVM. Chisel still invoked firtool each time. Veryl ran only as a fresh CLI, so compare it with XDL in that group.
- [Cold builds](docs/measurements/hdl-2026-12-30/edits.csv) started fresh processes for seven runs with dependencies already installed. Each Scala build recompiled into an empty class directory.
- **Memory** is the highest peak RSS of any generation process, excluding the simulator. Resident processes report their high-water mark since launch.

<details>
<summary>First requests, source edits, diagnostics and recovery</summary>

With the resident processes already running, the first 9-bit request took 8.931 ms for XDL, 476.660 ms for Chisel and 554.512 ms for SpinalHDL, including verification. These single observations are separate from the warm medians.

Each edit ran seven times under cold-build conditions. The error case stops at the first diagnostic naming the missing variable. The other timings include all 256 testbench steps.

| Edit (median ms) | XDL | Chisel | SpinalHDL | Veryl |
| --- | ---: | ---: | ---: | ---: |
| Swap the operands | 10.587 | 2535.706 | 2425.987 | 16.298 |
| Rename a port | 10.807 | 2547.176 | 2554.429 | 16.117 |
| First undefined-name diagnostic | 3.526 | 1238.122 | 1198.863 | 7.889 |
| Recheck after the fix | 10.916 | 2552.429 | 2488.262 | 16.519 |

</details>

On the [dual-clock recorder](experiments/stage136/README.md), the Veryl CLI was faster than both resident JVMs. Switching back to a 6-bit tag and checking 3,120 steps took [a median of 25.249 ms over 11 runs](docs/measurements/hdl-2026-12-30/recorder.csv) for resident XDL, 26.396 ms for the XDL CLI, 35.927 ms for the Veryl CLI, 44.058 ms for resident SpinalHDL and 51.139 ms for resident Chisel.

### When does a misplaced flag become visible?

In a [three-stage sampling circuit](experiments/hdl_history/README.md), 13 bits of data and a one-bit `valid` flag make a 14-bit word in either order. We moved `valid` from the low bit to the high bit. All four designs compiled, but after sampling `valid=1, data=0` they all returned `8192` instead of `1` in cycle 4.

Replaying both versions with `xdl diff`, `--sim` and `--state slots` shows that the registers already differ in **cycle 2**. Tracing output bit 13 in cycle 4 with `xdl trace` leads back to `valid` instead of [the original `data` input](experiments/hdl_history/Trial.xdl#L11).

For this circuit, Veryl preserved SV parameters so the recipient could change the width, depth and flag position at instantiation. The XDL, Chisel and SpinalHDL builds produced SV specialized for the requested configuration.

### Is the smallest circuit also the fastest?

The [five-way round-robin arbiter](experiments/hdl_stream/README.md) test on an iCE40 HX8K observes only the grant signal. The XDL standard library implementation used the fewest logic cells (LCs), while the SpinalHDL implementation had the shortest internal path.

| Five-way arbiter | Flip-flop bits | LUT4s | LCs | Worst setup path (ns) |
| --- | ---: | ---: | ---: | ---: |
| XDL [`std.stream.arbitrate`](stdlib/std/stream/arbitrate.xdl) | 5 | 28 | 33 | 10.539 |
| [XDL handwritten](experiments/stage94/xdl/arb.xdl) | 10 | 23 | 34 | 11.869 |
| Chisel | 8 | 30 | 38 | 8.859 |
| SpinalHDL | 7 | 41 | 46 | 8.320 |
| Veryl | 10 | 33 | 43 | 11.680 |

The timing column shows the longest register-to-register path in a single clock domain across three place-and-route seeds. In the [dual-clock recorder](docs/measurements/hdl-2026-12-30/dual-clock.json), widening the payload from 8 to 16 bits added 56 flip-flop bits to all four designs. The XDL version used all eight HX8K global buffers.

## Where to go next

- **Pass typed data:** Connect an arbiter, a slot, a FIFO, a pipeline and a broadcaster with [`std.stream`](docs/stage-126.md). The [nine-cycle example](examples/std/README.md#一条命令两个接收端) shows two consumers acknowledging the same item independently.
- **Integrate existing designs:** [Check external RTL](docs/stage-133.md) against its model or [generate XDL, C/C++ and Rust interfaces](docs/stage-131-regmap.md) from a register map.
- **Work with signed values:** Use [`sint[W]`](docs/stage-104.md) to preserve signedness across products, comparisons and ports. The [position readout](examples/std/README.md#一个位置两路独立读取) delivers each corrected value to two independent readers.
- **Check wiring and timing behavior:** [Trace signal sources](docs/stage-126-wiring.md) to catch swapped wires of the same width, or [check a response deadline](docs/stage-127.md) and replay a counterexample.
- **Design a circuit:** [Parameterized adder](examples/adder/next.xdl), [clocks and resets](docs/clocking.md), [memory and clock domain crossings](docs/storage.md).
- **Size a packed record:** Use [derived constants, `const fn` and `$packed_width`](docs/compile-time.md) to [pad a record to a byte boundary](examples/compile_time/frame.xdl).
- **Check interfaces and libraries:** See how [typed frames](examples/sampling/typed/README.md) catch transposed dimensions at compile time. Run [`xdl catalog check --catalog stdlib/catalog.toml`](docs/native-catalog.md) to check public signatures directly.
- **Move records between clocks:** [Group, cross and unpack samples](examples/std/transport.xdl), or see how [reordering two flags](docs/stage-137-recorder.md) broke hand-written bit slices in the recorder.
- **Build a project:** Run tests with [`xdl project`](docs/stage-131-project.md). Pass [source libraries](docs/logical-libraries.md) with `--library-root` and [primitive packages](docs/stage-133-packages.md) with `--extension`. XDL does not search beside source files automatically.
- **Write a circuit with Codex:** Try the [`$xdl` skill](.agents/skills/xdl/SKILL.md): “`$xdl` Change Blink to 5 Hz. Check two full cycles at a reduced clock rate, then emit SystemVerilog for a 50 MHz input.” The skill includes [eight runnable examples](.agents/skills/xdl/assets/).
- **Check syntax for your build:** Run [`xdl explain sync`](docs/stage-157.md) for a complete circuit with expected outputs. Use [`nat` for counts that can be zero and `bool` for switches](docs/stage-158-params.md).
- **Connect an editor or AI agent:** Preview multi-file edits with [`xdl editor edit` or LSP](docs/stage-162.md). Use [`--session-v1`](docs/stage-159.md) to review successive drafts in one process.
- **Debug a failure:** Find the first mismatch with [`assist --review --compact`](docs/stage-160.md), follow actual writes with [`trace`](docs/stage-161.md), and use [`mutants`](docs/stage-163.md) to find faults your tests miss.
- **Simulation:** [Static LLVM ORC build](docs/stage-7d3.md#静态单文件构建) · [512-bit asynchronous FIFO](experiments/stage143fifo/README.md) · [Python-free toolchain](docs/python-independence.md).
- **Explore the results:** [Compiler and simulator performance](docs/stage-111.md) · [Cold and warm replay times](docs/stage-156.md#合并后实际等待) · [System tests](docs/stage-112-systems.md).

## Versions and access

The new syntax requires an `xdl` built from the current source tree. The [private 1.0.1 release](docs/1.0.1.md) ships a static Linux x86-64 binary and a five-cycle smoke test using the [older `exact_div` and `bits` syntax](examples/blink/next.xdl). The development branch uses lowercase names for standard library components. Follow the [migration guide](docs/stage-103-delivery-upgrade.md) to update callers, library roots and lockfiles together.

All rights reserved for XDL's own materials. Internal use is limited to current members of the private repository. See [usage terms and third-party notices](RIGHTS.md).
