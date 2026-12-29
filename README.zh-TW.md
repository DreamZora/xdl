# XDL

[简体中文](README.md) · **繁體中文** · [English](README.en.md) · [日本語](README.ja.md)

**XDL 是一種獨立的參數化硬體描述語言。** 只要一個 `xdl` 執行檔，就能檢查設計、執行模擬，並直接產生可合成的 RTL 或通用閘級網表。

[語法](docs/syntax.md) · [標準函式庫](stdlib/README.md) · [範例](examples/) · [開發藍圖](docs/roadmap.md) · [下載 1.0.1](docs/1.0.1.md)

## 為什麼要開發 XDL

XDL 希望縮短工程師和 AI 從修改設計到驗證電路所需的時間。即使只改了 LED 的閃爍頻率，工程師也要能回答：**LED 在第幾個時脈正緣切換？產生的 RTL 對應到哪一行原始碼？**

XDL 借鏡 [Chisel 和 SpinalHDL](docs/hdl-lessons.md) 的做法，用參數描述一系列電路，讓設計者直接在 HDL 中寫明位元寬度、時脈觸發邊緣和狀態更新規則。編譯和模擬共用同一份硬體模型。改完一行，就能立刻用相同的輸入重跑模擬，找出第一個不符預期的訊號，再回頭查看對應的原始碼。

## 點亮第一顆 LED：Blink

將 **50 MHz** 的輸入時脈分頻，讓 LED 以 **2 Hz** 閃爍。一次完整的亮滅需要 25,000,000 個時脈週期，亮、滅各 250 ms。因此每經過 **12,500,000** 個時脈正緣，LED 就會切換一次狀態。

![解除重設後，LED 在 250 ms 和 750 ms 亮起，在 500 ms 和 1000 ms 熄滅](examples/blink/cycle.svg)

以下將 [Blink 模組](examples/blink/next.xdl)的 `BLINK_HZ` 預設值設為 `2`：

```xdl
module Blink[CLK_HZ: pos = 50_000_000, BLINK_HZ: pos = 2](
    in clk: clock, in rst: bit, out led: bit
) {
    const HALF = exact_div(CLK_HZ, 2 * BLINK_HZ)

    sync rising(clk) reset high(rst) {
        reg count: uint[bits(HALF - 1)] = 0
        reg lit: bit = 0
        let tick = count == HALF - 1

        next count = tick ? 0 : count +% 1
        next lit = tick ? !lit : lit
        drive led = lit
    }
}
```

`tick` 是切換條件，整個電路只有 `clk` 一個時脈。兩個 `next` 都讀取正緣前的值，在同一個正緣更新暫存器。`drive` 把 `lit` 的目前值直接接到輸出腳位，不必再等一個時脈週期。

## 產生 RTL 與網表

在儲存庫根目錄用 Rust 和 Cargo 建置 `xdl`。建置完成後，編譯一般 XDL 專案或使用內建直譯器模擬，都不需要 Scala、Python 或外部模擬器。

儲存庫裡的範例預設為 1 Hz。用 `-P` 指定上述參數，就能直接試跑，不必修改檔案：

```sh
cargo build --release --locked --bin xdl
target/release/xdl examples/blink/next.xdl \
  -P CLK_HZ=50_000_000 -P BLINK_HZ=2 --emit sv
```

計數器從 0 數到 12,499,999，需要 24 個位元。在產生的 SystemVerilog 中，反相邏輯旁的 `// xdl:12:25` 指向[原始檔第 12 行](examples/blink/next.xdl#L12)第 25 個字元。

```systemverilog
lit <= (tick ? (!lit) : lit);  // xdl:12:25
```

改用 `--emit v` 可輸出 Verilog-2001，`--emit rtlil` 輸出字組層級的 RTLIL，`--emit gates` 輸出通用閘級 RTLIL。需要讓合成工具推導出區塊 RAM 時，請選 RTL 或字組層級的 RTLIL。閘級輸出會把記憶體[展開成正反器和邏輯閘](docs/stage-101-devices.md)。

### 不用開發板，模擬一次完整的亮滅週期

```sh
target/release/xdl examples/blink/next.xdl \
  -P CLK_HZ=12 -P BLINK_HZ=2 --sim examples/blink/cycle.jsonl
```

快速模擬時，只將輸入時脈參數降為 12 Hz，閃爍頻率仍為 2 Hz，LED 每 3 個時脈週期切換一次。[這組測試](examples/blink/cycle.jsonl)涵蓋七個正緣：第 1 個正緣同步重設，第 4 個正緣亮起，第 7 個正緣熄滅。最後一行應顯示 `"checked":7` 和 `"status":"ok"`。

試著把測試指令中的 `12` 換成 `13`。這時半週期需要 3.25 個時脈週期，`exact_div` 會在[第 4 行](examples/blink/next.xdl#L4)回報 `E_DIV`，避免因取整而改變閃爍頻率。

## 同一顆 LED，四種寫法

四種寫法都在時脈正緣觸發，並在 `rst` 為高電位時同步重設。以 50 MHz 輸入逐週期模擬，解除重設後，四種電路的 LED 都在第 **12,500,000** 個正緣亮起，第 **25,000,000** 個正緣熄滅。點選語言名稱即可查看完整模組。

| 語言 | 計數器位元寬度 | 反相或維持原值 |
| --- | --- | --- |
| [XDL](examples/blink/next.xdl) | `bits(HALF - 1)` | `next lit = tick ? !lit : lit` |
| [SystemVerilog](examples/blink/compare/Blink.sv) | `HALF > 1 ? $clog2(HALF) : 1` | `if (tick) lit <= !lit;` |
| [Chisel](examples/blink/compare/Chisel.scala) | `log2Ceil(half).max(1)` | `when(tick) { lit := !lit }` |
| [SpinalHDL](examples/blink/compare/SpinalHDL.scala) | `log2Up(half).max(1)` | `when(tick) { lit := !lit }` |

後三種寫法在條件不成立時，暫存器會自動維持原值。XDL 把反相和維持原值兩種情況都寫進同一條 `next` 方程式。只看這一行，就知道未重設時 `lit` 如何更新。

## 下一步

- **修改電路**：參考[參數化加法器](examples/adder/next.xdl)、[時脈與重設](docs/clocking.md)、[記憶體與跨時脈域傳輸](docs/storage.md)。
- **建立專案**：用 `--library-root` 指定[原始碼函式庫](docs/logical-libraries.md)，用 `--extension` 載入[廠商或自訂的原語套件](docs/stage-55.md)。即使放在原始碼所在的目錄，這兩類相依項目也不會自動載入。
- **整合編輯器或 AI**：用 [`--session-v1`](docs/development-validation.md#日常操作) 重複使用編譯結果和模擬計畫，透過[原始碼對照表](docs/rtl-readability.md)追蹤產生的訊號。
- **查看實測結果**：[四種語言的同題比較](docs/stage-94.md) · [編譯與模擬效能](docs/stage-100.md) · [大型專案與候選版本驗證](docs/stage-103.md)。

## 版本與使用範圍

上述範例使用目前儲存庫中的原始碼，模擬七個時脈週期。[私有發行版 1.0.1](docs/1.0.1.md) 提供 Linux x86-64 靜態連結執行檔，內附五個時脈週期的簡短測試。開發版的標準函式庫元件已改用小寫命名。升級時，請依照[移轉指南](docs/stage-103-delivery-upgrade.md)一併更新呼叫端、函式庫根目錄和鎖定檔。

XDL 專案自有的程式碼、文件和範例保留所有權利，僅供私有儲存庫的現有成員內部使用。詳見[使用範圍與第三方聲明](RIGHTS.md)。
