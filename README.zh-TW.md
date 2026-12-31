<h1 align="center">Xumi</h1>

<p align="center">
  <a href="README.md">简体中文</a> ·
  <strong>繁體中文</strong> ·
  <a href="README.en.md">English</a>
</p>

<p align="center">
  <strong>獨立的參數化硬體描述語言</strong><br>
  讓工程師看懂硬體行為，讓 AI 快速建構、修改、驗證與最佳化電路。
</p>

<p align="center">
  <a href="https://github.com/DreamZora/xumi"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/badges/mark-github-dark.svg"><img
    src="https://raw.githubusercontent.com/primer/octicons/29e4a4b83fd280f6bb05ac903e5ea36aa80001b7/icons/mark-github-16.svg" width="20" height="20" align="middle" alt="GitHub"></picture></a>&nbsp;&nbsp;
  <a href="https://github.com/DreamZora/xumi/releases"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/badges/tag-dark.svg"><img
    src="https://raw.githubusercontent.com/primer/octicons/29e4a4b83fd280f6bb05ac903e5ea36aa80001b7/icons/tag-16.svg" width="20" height="20" align="middle" alt="發行版"></picture></a>&nbsp;&nbsp;
  <a href="https://github.com/DreamZora/xumi/issues"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/badges/issue-opened-dark.svg"><img
    src="https://raw.githubusercontent.com/primer/octicons/29e4a4b83fd280f6bb05ac903e5ea36aa80001b7/icons/issue-opened-16.svg" width="20" height="20" align="middle" alt="議題"></picture></a>&nbsp;&nbsp;
  <a href="https://github.com/DreamZora/xumi/actions/workflows/ci.yml"><img src="https://github.com/DreamZora/xumi/actions/workflows/ci.yml/badge.svg?branch=main" align="middle" alt="CI"></a>
</p>

<p align="center">
  <a href="#run-blink">點燈</a> ·
  <a href="#comparison">實測</a> ·
  <a href="docs/syntax.md">語法</a> ·
  <a href="stdlib/README.md">標準函式庫</a> ·
  <a href="examples/">範例</a> ·
  <a href="integrations/xmake/README.md">Xmake</a> ·
  <a href="docs/xumi-migration.md">改名遷移</a> ·
  <a href="docs/roadmap.md">藍圖</a>
</p>

<a name="run-blink"></a>

## Blink · 50 MHz → 2 Hz

![解除重設後，LED 在 250 ms 和 750 ms 亮起，在 500 ms 和 1000 ms 熄滅](examples/blink/cycle.svg)

[LED](examples/blink/compare/Blink.xum) 每 **12,500,000** 個正緣切換一次，亮、滅各 250 ms。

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

`/` 要求整除，內建函式 [`$uint_bits`](docs/syntax.md#编译期运算) 算出計數器需要 **24 位元**。兩者都在編譯期求值，不會產生硬體除法器。

<a name="hardware-diff"></a>

在儲存庫根目錄建置 `xumi`，匯出 RTL 與網表並執行模擬，[不需要 Scala 或 Python](docs/python-independence.md)：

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

[12 Hz 短測](examples/blink/cycle.jsonl)：第 4 拍亮起，第 7 拍熄滅。[閃爍頻率減半](docs/stage-113.md)：計數器從 24 位元增至 25 位元。

**同一電路的另外三種寫法**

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

[原始碼](examples/blink/compare/Blink.sv)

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

[原始碼](examples/blink/compare/Chisel.scala)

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

[原始碼](examples/blink/compare/SpinalHDL.scala)

</details>

<a name="comparison"></a>

## 四種 HDL 實測

### 漏接 `last`，何時能發現？

![Xumi 和 SpinalHDL 在產生 RTL 前分別回報缺少欄位、暫存器未賦值；Chisel 和 Veryl 產生了 RTL，模擬第 45 步才發現 last 應為 1、實際為 0。](docs/measurements/hdl-2026-12-30/xumi-language.zh-TW.svg)

在[雙時脈記錄器](experiments/stage136/README.md)中刻意漏接 A 路的訊框結束旗標。兩份 Scala 實作原本整組連接，[注入錯誤時](experiments/stage136/faults.py#L82-L89)先改為逐欄賦值。

### 迭代效能：從變更參數到驗證通過

[9 位元乘加器](experiments/stage94/README.md)變更參數 101 次，取中位數。左欄為產生 SV 的時間，右欄包含產生 SV、Icarus 編譯與 256 步驗證。Xumi V1 與 JVM 常駐，CLI 每次重啟。

![Xumi 常駐產生 SV 需 0.248 ms，完成驗證共 8.966 ms。常駐 SpinalHDL、Chisel 需 14.394、21.410 ms；重啟 CLI 時 Xumi、Veryl 需 10.354、15.732 ms。](docs/measurements/hdl-2026-12-30/xumi-mac.svg)

[5 位元乘加器](docs/measurements/hdl-2026-12-30/warm.csv)驗證 256 步，[雙時脈記錄器](docs/measurements/hdl-2026-12-30/recorder.csv)改回 6 位元標籤後驗證 3,120 步。兩欄分別取 101 次、11 次中位數，均為總耗時。

![5 位元乘加器 / 雙時脈記錄器（ms）：Xumi 常駐 8.628 / 25.249，SpinalHDL 13.645 / 44.058，Chisel 21.131 / 51.139，Xumi CLI 9.944 / 26.396，Veryl CLI 15.627 / 35.927。](docs/measurements/hdl-2026-12-30/xumi-workloads.svg)

### 冷啟動、常駐程序首次請求與記憶體峰值

[冷啟動](docs/measurements/hdl-2026-12-30/edits.csv)取 7 輪中位數，橫軸為對數刻度。建置、交換乘數、連接埠改名與修正均計時至驗證通過；診斷只計時至首次回報未定義變數。Scala 每輪重新編譯。

![冷啟動（ms），依圖中順序： Xumi 10.869 / 10.587 / 10.807 / 3.526 / 10.916；Veryl 16.052 / 16.298 / 16.117 / 7.889 / 16.519；SpinalHDL 2439.354 / 2425.987 / 2554.429 / 1198.863 / 2488.262；Chisel 2529.648 / 2535.706 / 2547.176 / 1238.122 / 2552.429。](docs/measurements/hdl-2026-12-30/xumi-cold.svg)

[常駐程序首次請求](docs/measurements/hdl-2026-12-30/warm.csv)計時至驗證通過，只測一次。CLI 每次重啟，不適用（—）。右欄是變更參數產生 SV 時的記憶體峰值。

![常駐程序首次請求（ms）：Xumi 8.931，SpinalHDL 554.512，Chisel 476.660。峰值 RSS（MiB）依序為 8.14、182.26、168.23；Xumi CLI 7.50，Veryl CLI 24.08。](docs/measurements/hdl-2026-12-30/xumi-session.svg)

### 五路仲裁：面積與時序

[Xumi 標準函式庫版](experiments/hdl_stream/README.md)（std）比[手寫版](experiments/stage94/xumi/arb.xum)（base）少用 1 個邏輯單元。比較三個繞線種子的最差值，SpinalHDL 的同時脈域建立路徑最短。

![五路仲裁：Xumi 標準函式庫版 33 LC、10.539 ns，手寫版 34 LC、11.869 ns；Chisel 38 LC、8.859 ns；Veryl 43 LC、11.680 ns；SpinalHDL 46 LC、8.320 ns。](docs/measurements/hdl-2026-12-30/xumi-arbiter.svg)

[完整報告與原始資料 · 2026-12-30](docs/hdl-comparison-2026-12-30.md) · 更名前的 1.0.1 開發版 (`abe0b15f`) · Chisel 7.17.0 · SpinalHDL 1.15.1 · Veryl 0.23.0

[Alpha · 四種語言獨立修改](docs/hdl-comparison-alpha-172.md)

## 繼續探索

[等寬訊號誤接範例](experiments/hdl_history/README.md)：第 4 拍輸出才出錯，`xumi diff` 在第 2 拍就能找出狀態差異。用 [`xumi trace`](docs/stage-161.md) 追查寫入來源。

[時脈與重設](docs/clocking.md) · [記憶體與跨時脈域](docs/storage.md) · [串流介面](stdlib/README.md#传递带类型的数据) · [多檔案專案](docs/stage-153.md)<br>
[靜態連結 LLVM ORC](docs/stage-7d3.md#静态单文件构建) · [外部 RTL](docs/stage-133.md) · [編輯器](docs/stage-162.md) · [Xumi 技能](.agents/skills/xumi/SKILL.md)

---

[Xumi 0.1.0 Alpha 1 · Linux x86-64](docs/0.1.0-alpha.md) · [固定 RTL 套件](docs/stage-170.md) · [可調參數的 SV](docs/stage-171.md) · [舊版移轉](docs/stage-103-delivery-upgrade.md)

Xumi 自有材料採用 [NCRL 1.0 Draft 12](LICENSE)（原始碼可用） · [中文譯本](LICENSE.zh-CN.md) · [授權範圍](RIGHTS.md) · [修改版與編譯產物](docs/licensing/README.md)
