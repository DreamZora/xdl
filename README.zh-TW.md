<h1 align="center">XDL</h1>

<p align="center">
  <a href="README.md">简体中文</a> ·
  <strong>繁體中文</strong> ·
  <a href="README.en.md">English</a> ·
  <a href="README.ja.md">日本語</a>
</p>

<p align="center">
  <strong>XDL 是一種獨立的參數化硬體描述語言。</strong><br>
  只要一個 <code>xdl</code> 執行檔，就能檢查設計、執行模擬，並直接產生可合成的 RTL 或通用閘級網表。
</p>

<p align="center">
  <a href="https://github.com/DreamZora/xdl"><img src="docs/badges/github.svg" height="24" alt="GitHub 儲存庫"></a>
  <a href="https://github.com/DreamZora/xdl/releases/tag/v1.0.1"><img src="docs/badges/release.svg" height="24" alt="發行版 v1.0.1"></a>
  <a href="https://github.com/DreamZora/xdl/issues"><img src="docs/badges/issues.svg" height="24" alt="回報問題"></a>
</p>

<p align="center">
  <a href="#run-blink">編譯與模擬</a> ·
  <a href="docs/syntax.md">語法</a> ·
  <a href="stdlib/README.md">標準函式庫</a> ·
  <a href="examples/">範例</a> ·
  <a href="docs/roadmap.md">開發藍圖</a> ·
  <a href="docs/1.0.1.md">安裝指南</a>
</p>

## 為什麼要開發 XDL

XDL 希望縮短工程師和 AI 從修改設計到驗證電路所需的時間。即使只改了 LED 的閃爍頻率，工程師也要能回答：**LED 在第幾個時脈正緣切換？產生的 RTL 對應到哪一行原始碼？**

XDL 借鏡 [Chisel 和 SpinalHDL](docs/hdl-lessons.md) 的做法，用參數描述一系列電路，讓設計者直接在 HDL 中寫明位元寬度、時脈觸發邊緣和狀態更新規則。編譯和模擬共用同一份硬體模型。改完一行，就能立刻用相同的輸入重跑模擬，找出第一個不符預期的訊號，再回頭查看對應的原始碼。

## Blink：同一顆 LED，四種寫法

將 **50 MHz** 的輸入時脈分頻，讓 LED 以 **2 Hz** 閃爍。一次完整的亮滅需要 25,000,000 個時脈週期，亮、滅各 250 ms。因此每經過 **12,500,000** 個時脈正緣，LED 就會切換一次狀態。

![解除重設後，LED 在 250 ms 和 750 ms 亮起，在 500 ms 和 1000 ms 熄滅](examples/blink/cycle.svg)

四種寫法都在時脈正緣觸發，並在 `rst` 為高電位時同步重設。以 50 MHz 輸入逐週期模擬，解除重設後，四種電路的 LED 都在第 **12,500,000** 個正緣亮起，第 **25,000,000** 個正緣熄滅。

| 語言 | 計數器位元寬度 | 反相或維持原值 |
| :---: | --- | --- |
| [XDL](#blink-xdl) | `$uint_bits(HALF - 1)` | `next lit = tick ? !lit : lit` |
| [SystemVerilog](#blink-systemverilog) | `HALF > 1 ? $clog2(HALF) : 1` | `if (tick) lit <= !lit;` |
| [Chisel](#blink-chisel) | `log2Ceil(half).max(1)` | `when(tick) { lit := !lit }` |
| [SpinalHDL](#blink-spinalhdl) | `log2Up(half).max(1)` | `when(tick) { lit := !lit }` |

當 `tick` 不成立時，後三種寫法的暫存器會自動維持原值。XDL 把反相和維持原值兩種情況都寫進同一條 `next` 方程式。

<h3 align="center"><a name="blink-xdl" href="examples/blink/compare/Blink.xdl">XDL</a></h3>

**`/` 和 `$uint_bits` 都在編譯期求值，不會產生硬體除法器。** `/` 要求整除，`$uint_bits` 會算出表示非負整數所需的最少位元數。這裡 `HALF` 是 12,500,000，計數器需要 24 個位元。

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

前綴 `$` 用來區分[編譯期內建函式](docs/syntax.md#编译期运算)和使用者自訂函式。例如 `$floor_div(13, 4)` 得到 3，`$ceil_div(13, 4)` 得到 4。Blink 必須維持準確的閃爍頻率，因此用 `/` 要求整除。

`tick` 是切換條件，整個電路只有 `clk` 一個時脈。兩個 `next` 都讀取正緣前的值，在同一個正緣更新暫存器。`drive` 把 `lit` 的目前值直接接到輸出腳位，不必再等一個時脈週期。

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

## 產生 RTL 與網表

在儲存庫根目錄用 Rust 和 Cargo 建置 `xdl`。建置完成後，編譯一般 XDL 專案或使用內建直譯器模擬，都不需要 Scala、Python 或外部模擬器。

以下指令使用從目前原始碼建置的開發版。範例預設為 50 MHz 輸入、2 Hz 輸出。

```sh
cargo build --release --locked --bin xdl
target/release/xdl examples/blink/compare/Blink.xdl --emit sv
```

產生的 SystemVerilog 用 `count == 24'd12499999` 判斷何時切換 LED 的亮滅狀態。反相邏輯旁的 `// xdl:12:25` 指向[原始檔第 12 行](examples/blink/compare/Blink.xdl#L12)第 25 個字元。

```systemverilog
lit <= (tick ? (!lit) : lit);  // xdl:12:25
```

改用 `--emit v` 可輸出 Verilog-2001，`--emit rtlil` 輸出字組層級的 RTLIL，`--emit gates` 輸出通用閘級 RTLIL。需要讓合成工具推導出區塊 RAM 時，請選 RTL 或字組層級的 RTLIL。閘級輸出會把記憶體[展開成正反器和邏輯閘](docs/stage-101-devices.md)。

### 不用開發板，模擬一次完整的亮滅週期

```sh
target/release/xdl examples/blink/compare/Blink.xdl \
  -P CLK_HZ=12 --sim examples/blink/cycle.jsonl
```

快速模擬時，只將輸入時脈參數降為 12 Hz，閃爍頻率仍為 2 Hz，LED 每 3 個時脈週期切換一次。[這組測試](examples/blink/cycle.jsonl)涵蓋七個正緣：第 1 個正緣同步重設，第 4 個正緣亮起，第 7 個正緣熄滅。最後一行應顯示 `"checked":7` 和 `"status":"ok"`。

試著把測試指令中的 `12` 換成 `13`。這時半週期需要 3.25 個時脈週期，編譯器會在[第 4 行的除號](examples/blink/compare/Blink.xdl#L4)回報 `E_DIV`，避免取整後改變閃爍頻率。

## 下一步

- **修改電路**：參考[參數化加法器](examples/adder/next.xdl)、[時脈與重設](docs/clocking.md)、[記憶體與跨時脈域傳輸](docs/storage.md)。
- **依型別計算位元寬度**：用[參數列常數、`const fn` 和 `$packed_width`](docs/compile-time.md)將[記錄補齊到整數個位元組](examples/compile_time/frame.xdl)。
- **建立專案**：用 `--library-root` 指定[原始碼函式庫](docs/logical-libraries.md)，用 `--extension` 載入[廠商或自訂的原語套件](docs/stage-55.md)。即使放在原始碼所在的目錄，這兩類相依項目也不會自動載入。
- **整合編輯器或 AI**：用 [`--session-v1`](docs/development-validation.md#日常操作) 重複使用編譯結果和模擬計畫，透過[原始碼對照表](docs/rtl-readability.md)追蹤產生的訊號。
- **查看實測結果**：[四種語言的同題比較](docs/stage-94.md) · [編譯與模擬效能](docs/stage-100.md) · [大型專案與候選版本驗證](docs/stage-103.md)。

## 版本與使用範圍

新語法需要從目前原始碼建置的 `xdl`。[私有發行版 1.0.1](docs/1.0.1.md) 提供 Linux x86-64 靜態連結執行檔，沿用 [`exact_div` 和 `bits` 的舊寫法](examples/blink/next.xdl)，內附五個時脈週期的簡短測試。開發版的標準函式庫元件已改用小寫命名。升級時，請依照[移轉指南](docs/stage-103-delivery-upgrade.md)一併更新呼叫端、函式庫根目錄和鎖定檔。

XDL 專案自有的程式碼、文件和範例保留所有權利，僅供私有儲存庫的現有成員內部使用。詳見[使用範圍與第三方聲明](RIGHTS.md)。
