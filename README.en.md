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

## Generate RTL and netlists

Build from the repository root with Rust and Cargo. The same `xdl` binary provides compilation, simulation, [project management and editor support](docs/python-independence.md) without Scala or Python. Supply external tools only for the workflows you choose, such as synthesis, formal verification or place and route.

These commands use the development build. The example defaults to a 50 MHz input and a 2 Hz output.

```sh
cargo build --release --locked --bin xdl
target/release/xdl examples/blink/compare/Blink.xdl --emit sv
```

The generated SystemVerilog uses `count == 24'd12499999` to decide when to toggle the LED. The comment `// xdl:12:25` next to the toggle points to [line 12](examples/blink/compare/Blink.xdl#L12), column 25 of the XDL source.

```systemverilog
lit <= (tick ? (!lit) : lit);  // xdl:12:25
```

Use `--emit v` for Verilog-2001, `--emit rtlil` for word-level RTLIL or `--emit gates` for generic gate-level RTLIL. For block RAM inference, choose RTL or word-level RTLIL. Gate-level output [expands memories into flip-flops and gates](docs/stage-101-devices.md).

For JIT simulation on Linux x86-64, [link LLVM ORC statically into `xdl`](docs/stage-7d3.md#静态单文件构建). Run with `--engine orc` without installing LLVM on the target machine. The development build passes a complete frame through a [512-bit asynchronous FIFO](experiments/stage143fifo/README.md). Neither the interpreter nor ORC requires you to split the bus.

### Run a full blink without a board

```sh
target/release/xdl examples/blink/compare/Blink.xdl \
  -P CLK_HZ=12 --sim examples/blink/cycle.jsonl
```

For a quick simulation, lower just the input clock parameter to 12 Hz. The blink rate stays at 2 Hz, so the LED toggles every three cycles. The [seven-cycle test](examples/blink/cycle.jsonl) resets the circuit on the first rising edge. The LED turns on at edge 4 and off at edge 7. Look for `"checked":7` and `"status":"ok"` on the last line.

Try replacing `12` with `13` in the test. Each half-period would take 3.25 cycles. The compiler reports `E_DIV` at the [division operator on line 4](examples/blink/compare/Blink.xdl#L4) rather than silently changing the blink rate.

<a name="hardware-diff"></a>

### Does a slower blink need more hardware?

Keep the 50 MHz clock and change the blink rate from 2 Hz to 1 Hz. Compare both configurations without copying the source:

```sh
f=examples/blink/compare/Blink.xdl
target/release/xdl diff "$f" "$f" --new -P BLINK_HZ=1
```

The report shows `register_bits: 25 -> 26 (+1)`. A half-period now takes 25,000,000 cycles instead of 12,500,000. The counter grows from 24 bits to 25, while `lit` stays at one bit. These are logical register bits. Device utilization depends on synthesis and placement.

Use [`xdl diff old.xdl new.xdl`](docs/stage-113.md) to compare two designs, or add `--json` for scripts. The [multi-file sampling example](examples/sampling/README.md) combines arrays, generic payloads, compile-time lists and `connect`. Changing one leaf cuts register bits from 28 to 6 at the cost of one extra logic level after synthesis.

Add `--sim` to [compare behavior on the same inputs](docs/stage-128.md). In the write-port example, a swapped connection changes internal state in cycle 2 and corrupts a write in cycle 6. The final readback still matches. Add [synthesis budgets, equivalence or routing checks](docs/stage-136.md#同一次改动的五类证据) to compare hardware costs alongside behavior.

<a name="comparison"></a>

## Four HDLs: turnaround time and hardware cost

### How long does a parameter change take?

When switching the [fixed-point multiply–accumulate unit](experiments/stage94/README.md) from 5 bits back to **9 bits and two stages**, a resident XDL session produced SystemVerilog (SV) in **0.206 ms** at the median. Including compilation and all 256 testbench steps in Icarus, the median was **8.696 ms** and the 95th percentile was **9.126 ms**.

The table shows the 9-bit results. Both times are medians. The total includes SV generation and all 256 checks.

| Workflow | Language | SV ready (ms) | Total (ms) | Peak generation RSS (MiB) |
| --- | --- | ---: | ---: | ---: |
| Warm process | XDL | 0.206 | 8.696 | 5.73 |
| Warm process | Chisel | 11.470 | 20.005 | 168.61 |
| Warm process | SpinalHDL | 4.537 | 13.461 | 186.93 |
| Fresh CLI | XDL | 1.505 | 9.843 | 5.79 |
| Fresh CLI | Veryl | 7.082 | 15.233 | 24.08 |
| Cold build | XDL | 1.744 | 10.547 | 5.71 |
| Cold build | Chisel | 2592.908 | 2602.278 | 267.52 |
| Cold build | SpinalHDL | 2460.082 | 2469.705 | 267.86 |
| Cold build | Veryl | 7.617 | 16.580 | 24.02 |

- [Parameter changes](docs/measurements/hdl-review/warm.csv) alternated between 5 and 9 bits, with 101 runs per configuration. Warm runs reused XDL’s `--session-v1` or precompiled Scala classes and a resident JVM. Chisel still invoked firtool each time. Veryl ran only as a fresh CLI, so compare it with XDL in that group.
- [Cold builds](docs/measurements/hdl-review/edits.csv) started fresh processes for 7 runs, recompiling Scala into an empty class directory each time.
- **Memory** is the highest peak RSS of any generation process, excluding the simulator. Resident processes report their high-water mark since launch.

<details>
<summary>Source edits, error diagnostics and recovery</summary>

Each edit ran 7 times under the same cold-build conditions. The error case stops at the first diagnostic naming the missing variable. The other timings include all 256 testbench steps.

| Edit (median ms) | XDL | Chisel | SpinalHDL | Veryl |
| --- | ---: | ---: | ---: | ---: |
| Swap the operands | 10.520 | 2657.070 | 2540.503 | 15.675 |
| Rename a port | 10.521 | 2600.978 | 2518.398 | 15.952 |
| First undefined-name diagnostic | 3.288 | 1241.710 | 1188.292 | 7.867 |
| Recheck after the fix | 10.776 | 2583.598 | 2493.971 | 16.842 |

</details>

[Test setup and method](docs/hdl-review.md#复测环境): two fixed physical cores, XDL `02b79c42`, Chisel 7.17.0, SpinalHDL 1.15.1 and Veryl 0.23.0.

### What about the hardware?

The 9-bit implementations use similar resources on an iCE40 HX8K. A five-way arbiter shows a trade-off between area and timing.

| Hardware metric | XDL | Chisel | SpinalHDL | Veryl |
| --- | ---: | ---: | ---: | ---: |
| Multiply–accumulate, LUT4s | 228 | 228 | 228 | 231 |
| Arbiter, LUT4s | 23 | 30 | 41 | 33 |
| Arbiter, estimated frequency (MHz) | 84.3–91.2 | 112.9–114.9 | 120.2–128.4 | 85.6–85.7 |

Of these four arbiter implementations, XDL used the fewest LUT4s and SpinalHDL had the highest estimated clock frequency. The ranges span three place-and-route seeds and reflect only setup timing between registers in the same clock domain. See the [development build review, P95 and raw samples](docs/hdl-review.md) and [all six circuit comparisons](docs/stage-94.md).

### What can go wrong when you add tags to two streams?

The [dual-clock recorder](experiments/stage136/README.md) grows an 8-bit word into a 16-bit record with a tag, an error bit and a last bit. All four designs needed 56 more flip-flop bits. When we deliberately omitted one last bit, XDL and SpinalHDL caught it before RTL generation. The other two implementations showed the error during replay. The XDL design used all eight HX8K global buffers. See the [four designs, injected faults, cold builds and warm parameter changes](docs/stage-136-compare.md).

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
- **Explore the results:** [Compiler and simulator performance](docs/stage-111.md) · [Cold and warm replay times](docs/stage-156.md#合并后实际等待) · [System tests](docs/stage-112-systems.md).

## Versions and access

The new syntax requires an `xdl` built from the current source tree. The [private 1.0.1 release](docs/1.0.1.md) ships a static Linux x86-64 binary and a five-cycle smoke test using the [older `exact_div` and `bits` syntax](examples/blink/next.xdl). The development branch uses lowercase names for standard library components. Follow the [migration guide](docs/stage-103-delivery-upgrade.md) to update callers, library roots and lockfiles together.

All rights reserved for XDL's own materials. Internal use is limited to current members of the private repository. See [usage terms and third-party notices](RIGHTS.md).
