<h1 align="center">XDL</h1>

<p align="center">
  <a href="README.md">简体中文</a> ·
  <strong>繁體中文</strong> ·
  <a href="README.en.md">English</a>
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
  <a href="#hardware-diff">硬體差異</a> ·
  <a href="#comparison">同題實測</a> ·
  <a href="docs/syntax.md">語法</a> ·
  <a href="stdlib/README.md">標準函式庫</a> ·
  <a href="examples/">範例</a> ·
  <a href="docs/roadmap.md">開發藍圖</a> ·
  <a href="docs/1.0.1.md">安裝指南</a>
</p>

## 為什麼要開發 XDL

XDL 的目標是**讓工程師能直接讀懂硬體行為，讓 AI 能以低成本建構、修改、驗證和最佳化電路**。即使只改了 LED 的閃爍頻率，也要能回答：**LED 在第幾個時脈正緣切換？產生的 RTL 對應到哪一行原始碼？**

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

在儲存庫根目錄用 Rust 和 Cargo 建置。編譯、模擬、[專案管理和編輯器服務](docs/python-independence.md)都由同一個 `xdl` 提供，不需要 Scala 或 Python。選用合成、形式驗證或實體實作等外部流程時，才需要提供對應的工具。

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

在 Linux x86-64 上需要 JIT 加速時，可[將 LLVM ORC 靜態連結至 `xdl`](docs/stage-7d3.md#静态单文件构建)。執行時加上 `--engine orc`，目標機器無須安裝 LLVM。開發版的 [512 位元非同步 FIFO](experiments/stage143fifo/README.md) 直接傳送完整資料框，直譯器與 ORC 都不需要拆分匯流排。

### 不用開發板，模擬一次完整的亮滅週期

```sh
target/release/xdl examples/blink/compare/Blink.xdl \
  -P CLK_HZ=12 --sim examples/blink/cycle.jsonl
```

快速模擬時，只將輸入時脈參數降為 12 Hz，閃爍頻率仍為 2 Hz，LED 每 3 個時脈週期切換一次。[這組測試](examples/blink/cycle.jsonl)涵蓋七個正緣：第 1 個正緣同步重設，第 4 個正緣亮起，第 7 個正緣熄滅。最後一行應顯示 `"checked":7` 和 `"status":"ok"`。

試著把測試指令中的 `12` 換成 `13`。這時半週期需要 3.25 個時脈週期，編譯器會在[第 4 行的除號](examples/blink/compare/Blink.xdl#L4)回報 `E_DIV`，避免取整後改變閃爍頻率。

<a name="hardware-diff"></a>

### 閃爍頻率減半，硬體會變大嗎？

維持 50 MHz 輸入，將閃爍頻率從 2 Hz 改為 1 Hz。用同一個檔案比較兩組參數：

```sh
f=examples/blink/compare/Blink.xdl
target/release/xdl diff "$f" "$f" --new -P BLINK_HZ=1
```

報告顯示 `register_bits: 25 -> 26 (+1)`。半週期從 12,500,000 拍變成 25,000,000 拍，`count` 從 24 位元增加到 25 位元，`lit` 仍是 1 位元。這是邏輯暫存器的位元數，實際資源用量要看合成與佈局。

用 [`xdl diff old.xdl new.xdl`](docs/stage-113.md) 比較兩個專案，加上 `--json` 方便程式讀取。[多檔案取樣範例](examples/sampling/README.md)結合陣列、泛型資料、編譯期串列和 `connect`：只改一個子模組，暫存器從 28 位元減為 6 位元，合成後最長的組合路徑多一級。

加上 `--sim` 就能[用同一組輸入比對行為](docs/stage-128.md)。在寫入埠範例中，接錯一條等寬訊號線，第 2 拍內部狀態就改變了，第 6 拍才真的寫錯，最後一次讀回的值卻相同。還能加上[合成預算、等價或繞線檢查](docs/stage-136.md#同一次改动的五类证据)，分別查看功能和硬體成本。

<a name="comparison"></a>

## 四種 HDL 實測：修改、驗證與硬體成本

[2026-12-30 比較報告與原始資料](docs/hdl-comparison-2026-12-30.md)：XDL 1.0.1 開發版（`abe0b15f`）、Chisel 7.17.0、SpinalHDL 1.15.1、Veryl 0.23.0。計時固定使用兩個實體核心，未獨占整台機器。

### 改一次參數，要等多久？

把[定點乘加器](experiments/stage94/README.md)從 5 位元切回 **9 位元、兩級管線**，XDL 常駐工作階段用 **0.248 ms** 產生 SystemVerilog（SV），到驗證通過共 **8.966 ms**（P95 為 10.157 ms）。大部分時間花在產生 SV 之後。

兩個時間欄位皆為 9 位元組態的中位數。總耗時包括產生 SV、用 Icarus 編譯和跑完同一套 256 步測試。

| 情境 | 語言 | 產生 SV（ms） | 驗證總耗時（ms） | 產生階段峰值 RSS（MiB） |
| --- | --- | ---: | ---: | ---: |
| 常駐程序改參數 | XDL | 0.248 | 8.966 | 8.14 |
| 常駐程序改參數 | Chisel | 12.395 | 21.410 | 168.23 |
| 常駐程序改參數 | SpinalHDL | 4.654 | 14.394 | 182.26 |
| 重啟 CLI 變更參數 | XDL | 1.766 | 10.354 | 7.50 |
| 重啟 CLI 變更參數 | Veryl | 7.402 | 15.732 | 24.08 |
| 冷啟動完整建置 | XDL | 1.942 | 10.869 | 7.27 |
| 冷啟動完整建置 | Chisel | 2520.711 | 2529.648 | 270.51 |
| 冷啟動完整建置 | SpinalHDL | 2429.547 | 2439.354 | 264.91 |
| 冷啟動完整建置 | Veryl | 7.750 | 16.052 | 24.20 |

- [變更參數](docs/measurements/hdl-2026-12-30/warm.csv)：暖機後交替測試 5 位元與 9 位元，各 101 輪。常駐組沿用 XDL 的 `--session-v1` 或預先編譯的 Scala 類別和常駐 JVM，Chisel 每次仍呼叫 firtool。Veryl 只測了重啟 CLI，適合和同組的 XDL 比較。
- [冷啟動](docs/measurements/hdl-2026-12-30/edits.csv)：相依套件已安裝，7 輪皆啟動新程序，Scala 每輪都從空的類別目錄重新編譯。
- **記憶體**：取產生階段各程序的最高峰值，不含模擬器。常駐程序從啟動起統計。

<details>
<summary>首次請求、原始碼修改、錯誤診斷與修正後驗證</summary>

常駐程序啟動後，從首次請求 9 位元組態到驗證完成，XDL 需 8.931 ms、Chisel 476.660 ms、SpinalHDL 554.512 ms。每項只有一次，不計入暖機後的中位數。

以下修改各做 7 輪冷啟動測試。未定義變數一項計到首次指出變數名稱，其餘計到驗完 256 步。

| 操作（中位數，ms） | XDL | Chisel | SpinalHDL | Veryl |
| --- | ---: | ---: | ---: | ---: |
| 交換乘數順序 | 10.587 | 2535.706 | 2425.987 | 16.298 |
| 連接埠改名 | 10.807 | 2547.176 | 2554.429 | 16.117 |
| 未定義變數的首次診斷 | 3.526 | 1238.122 | 1198.863 | 7.889 |
| 修正後重新驗證 | 10.916 | 2552.429 | 2488.262 | 16.519 |

</details>

換成[雙時脈記錄器](experiments/stage136/README.md)，Veryl CLI 反而比兩種常駐 JVM 的實作更快。將標籤改回 6 位元並驗完 3,120 步，[11 輪的耗時中位數](docs/measurements/hdl-2026-12-30/recorder.csv)為 XDL 常駐 25.249 ms、XDL CLI 26.396 ms、Veryl CLI 35.927 ms、SpinalHDL 常駐 44.058 ms、Chisel 常駐 51.139 ms。

### 旗標放反了，第幾拍能發現？

在[三級取樣電路](experiments/hdl_history/README.md)中，13 位元資料和 1 位元的 `valid` 不論怎麼串接都是 14 位元。刻意把 `valid` 從最低位移到最高位，四種實作都能編譯。取樣時輸入 `valid=1, data=0`，第 4 拍的輸出卻都是 `8192`，而非預期的 `1`。

用 `xdl diff` 加上 `--sim` 和 `--state slots` 重播兩版，**第 2 拍**就能看到暫存器寫入了不同的值。再用 `xdl trace` 回查第 4 拍輸出的位元 13，發現它來自 `valid`，而非[原本的 `data`](experiments/hdl_history/Trial.xdl#L11)。

交付同一電路時，Veryl 保留了 SV 參數，下游只要修改實例參數就能調整位元寬度、級數和旗標位置。這次 XDL、Chisel 和 SpinalHDL 匯出的 SV 已依指定組態展開。

### 面積較小，時序也較好嗎？

在 iCE40 HX8K 上，[五路輪詢仲裁器](experiments/hdl_stream/README.md)只比對授權訊號。XDL 標準函式庫版占用的邏輯單元（LC）最少，SpinalHDL 版的內部路徑最短。

| 五路仲裁器 | 正反器位元數 | LUT4 | LC | 最慢建立路徑（ns） |
| --- | ---: | ---: | ---: | ---: |
| XDL [`std.stream.arbitrate`](stdlib/std/stream/arbitrate.xdl) | 5 | 28 | 33 | 10.539 |
| [XDL 手寫版](experiments/stage94/xdl/arb.xdl) | 10 | 23 | 34 | 11.869 |
| Chisel | 8 | 30 | 38 | 8.859 |
| SpinalHDL | 7 | 41 | 46 | 8.320 |
| Veryl | 10 | 33 | 43 | 11.680 |

表中只統計同一時脈域內暫存器之間的建立時間，取三個佈局繞線種子中的最慢值。[雙時脈記錄器](docs/measurements/hdl-2026-12-30/dual-clock.json)的資料從 8 位元擴充為 16 位元時，四種實作都增加了 56 個正反器位元，XDL 版用完了 HX8K 的 8 個全域緩衝器。

## 下一步

- **傳遞具型別的資料**：用 [`std.stream`](docs/stage-126.md) 串接仲裁、單槽、FIFO、管線和廣播。執行[九拍範例](examples/std/README.md#一条命令两个接收端)觀察兩個接收端各自確認。
- **整合既有專案**：用[外部 RTL 比對](docs/stage-133.md)驗證既有 IP；用[暫存器表](docs/stage-131-regmap.md)同步產生 XDL、C/C++ 與 Rust 介面。
- **處理二補數**：用 [`sint[W]`](docs/stage-104.md) 在乘積比較和連接埠之間保留符號。參考[位置讀取範例](examples/std/README.md#一个位置两路独立读取)，將同一個修正值分別交給兩個接收端。
- **檢查接線與時序行為**：用[來源檢查](docs/stage-126-wiring.md)找出等寬訊號誤接，用[回應期限檢查](docs/stage-127.md)重播反例。
- **修改電路**：參考[參數化加法器](examples/adder/next.xdl)、[時脈與重設](docs/clocking.md)、[記憶體與跨時脈域傳輸](docs/storage.md)。
- **依型別計算位元寬度**：用[參數列常數、`const fn` 和 `$packed_width`](docs/compile-time.md)將[記錄補齊到整數個位元組](examples/compile_time/frame.xdl)。
- **檢查介面與函式庫**：看[具名取樣資料](examples/sampling/typed/README.md)如何在編譯時找出行列誤接。用 [`xdl catalog check --catalog stdlib/catalog.toml`](docs/native-catalog.md) 直接核對公開簽章。
- **傳送一組記錄**：用[分組收發與跨時脈佇列](examples/std/transport.xdl)傳送記錄；[雙時脈記錄器](docs/stage-137-recorder.md)展示欄位換序如何讓手寫的位元切片讀錯。
- **建立專案**：用 [`xdl project`](docs/stage-131-project.md) 建置與測試。用 `--library-root` 指定[原始碼函式庫](docs/logical-libraries.md)，用 `--extension` 指定[原語套件](docs/stage-133-packages.md)，不會自動從原始碼所在的目錄載入。
- **用 Codex 寫電路**：呼叫 [`$xdl` 技能](.agents/skills/xdl/SKILL.md)，例如「`$xdl` 把 Blink 改成 5 Hz，先縮小參數驗證兩個完整週期，再產生輸入為 50 MHz 的 SystemVerilog」。技能附有[八組可執行範例](.agents/skills/xdl/assets/)。
- **查詢目前版本的寫法**：執行 [`xdl explain sync`](docs/stage-157.md) 取得含預期結果的完整電路。參數可用 [`nat` 表示展開零次、`bool` 表示開關](docs/stage-158-params.md)。
- **整合編輯器或 AI**：用 [`xdl editor edit` 或 LSP](docs/stage-162.md) 預覽跨檔案修改，透過 [`--session-v1`](docs/stage-159.md) 連續檢查草稿。
- **排查錯誤**：用 [`assist --review --compact`](docs/stage-160.md) 查第一處差異，透過 [`trace`](docs/stage-161.md) 追查實際寫入，用 [`mutants`](docs/stage-163.md) 檢查現有測試會漏掉哪些錯誤。
- **查看實測結果**：[編譯與模擬效能](docs/stage-111.md) · [合併版冷啟動與暖機後的耗時](docs/stage-156.md#合并后实际等待) · [三類系統驗證](docs/stage-112-systems.md)。

## 版本與使用範圍

新語法需要從目前原始碼建置的 `xdl`。[私有發行版 1.0.1](docs/1.0.1.md) 提供 Linux x86-64 靜態連結執行檔，沿用 [`exact_div` 和 `bits` 的舊寫法](examples/blink/next.xdl)，內附五個時脈週期的簡短測試。開發版的標準函式庫元件已改用小寫命名。升級時，請依照[移轉指南](docs/stage-103-delivery-upgrade.md)一併更新呼叫端、函式庫根目錄和鎖定檔。

XDL 專案自有的程式碼、文件和範例保留所有權利，僅供私有儲存庫的現有成員內部使用。詳見[使用範圍與第三方聲明](RIGHTS.md)。
