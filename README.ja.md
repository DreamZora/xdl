<h1 align="center">XDL</h1>

<p align="center">
  <a href="README.md">简体中文</a> ·
  <a href="README.zh-TW.md">繁體中文</a> ·
  <a href="README.en.md">English</a> ·
  <strong>日本語</strong>
</p>

<p align="center">
  <strong>XDL は、パラメータで回路を構成できる独立したハードウェア記述言語です。</strong><br>
  設計のチェックからシミュレーション、合成可能な RTL や汎用ゲートレベルネットリストの直接生成まで、<code>xdl</code> ひとつで行えます。
</p>

<p align="center">
  <a href="https://github.com/DreamZora/xdl"><img src="docs/badges/github.svg" height="24" alt="GitHub リポジトリ"></a>
  <a href="https://github.com/DreamZora/xdl/releases/tag/v1.0.1"><img src="docs/badges/release.svg" height="24" alt="リリース v1.0.1"></a>
  <a href="https://github.com/DreamZora/xdl/issues"><img src="docs/badges/issues.svg" height="24" alt="問題を報告"></a>
</p>

<p align="center">
  <a href="#run-blink">ビルドとシミュレーション</a> ·
  <a href="docs/syntax.md">文法</a> ·
  <a href="stdlib/README.md">標準ライブラリ</a> ·
  <a href="examples/">サンプル</a> ·
  <a href="docs/roadmap.md">ロードマップ</a> ·
  <a href="docs/1.0.1.md">インストール</a>
</p>

## なぜ XDL を作ったのか

XDL の目標は、設計者と AI が回路を変更してから動作を確認するまでの時間を短くすることです。LED の点滅周波数を変えるだけでも、**何クロック目で LED が反転するのか、生成された RTL がソースのどの行に対応するのか**を確かめられることが重要です。

XDL は、ひとつの記述からパラメータの異なる回路を生成するという [Chisel や SpinalHDL](docs/hdl-lessons.md) の考え方を取り入れ、ビット幅、クロックエッジ、状態の更新を HDL 自体で記述できるようにしました。コンパイラとシミュレータは同じハードウェアモデルを使います。1 行書き換えたら、すぐに同じ入力で再実行し、最初に期待値と異なった信号からソースの該当箇所をたどれます。

## Blink：4 言語で Lチカ

**50 MHz** の入力クロックを分周して、LED を **2 Hz** で点滅させます。点滅の 1 周期は 25,000,000 クロックで、点灯と消灯がそれぞれ 250 ms です。つまり **12,500,000** クロックごとに LED を反転させます。

![リセット解除後、250 ms と 750 ms で点灯し、500 ms と 1000 ms で消灯](examples/blink/cycle.svg)

どの実装もクロックの立ち上がりで動作し、アクティブ High の同期リセットを使います。50 MHz で各サイクルを検証したところ、いずれもリセット解除後 **12,500,000** 回目の立ち上がりで点灯し、**25,000,000** 回目で消灯しました。

| 言語 | カウンタのビット幅 | 反転または保持 |
| :---: | --- | --- |
| [XDL](#blink-xdl) | `$uint_bits(HALF - 1)` | `next lit = tick ? !lit : lit` |
| [SystemVerilog](#blink-systemverilog) | `HALF > 1 ? $clog2(HALF) : 1` | `if (tick) lit <= !lit;` |
| [Chisel](#blink-chisel) | `log2Ceil(half).max(1)` | `when(tick) { lit := !lit }` |
| [SpinalHDL](#blink-spinalhdl) | `log2Up(half).max(1)` | `when(tick) { lit := !lit }` |

後の 3 つの例では、`tick` が偽のとき、レジスタは暗黙に値を保持します。XDL では反転と保持を 1 つの `next` 式に書きます。

<h3 align="center"><a name="blink-xdl" href="examples/blink/compare/Blink.xdl">XDL</a></h3>

**`/` と `$uint_bits` はコンパイル時に評価されるため、除算回路は生成されません。** `/` は割り切れる場合にのみ使えます。`$uint_bits` は非負整数を表すのに必要な最小ビット幅を求めます。ここでは `HALF` が 12,500,000 となり、カウンタの幅は 24 ビットです。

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

接頭辞 `$` は、[コンパイル時の組み込み関数](docs/syntax.md#编译期运算)とユーザー定義関数を区別します。`$floor_div(13, 4)` は 3、`$ceil_div(13, 4)` は 4 を返します。Blink では点滅周波数を正確に保つため、丸めずに `/` を使います。

`tick` は LED を反転させる条件で、クロックは `clk` だけです。2 つの `next` はどちらも立ち上がり直前の値を参照し、同じエッジでレジスタを更新します。`drive` は `lit` の現在値を出力ピンに接続するので、余分な 1 サイクルの遅延は生じません。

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

## RTL とネットリストを生成する

リポジトリのルートで Rust と Cargo を使ってビルドします。ビルド後は、通常の XDL プロジェクトのコンパイルとインタプリタによるシミュレーションに Scala、Python、外部シミュレータは不要です。

以下のコマンドでは現在のソースからビルドした開発版を使います。サンプルの既定値は入力 50 MHz、出力 2 Hz です。

```sh
cargo build --release --locked --bin xdl
target/release/xdl examples/blink/compare/Blink.xdl --emit sv
```

生成された SystemVerilog では、`count == 24'd12499999` で LED を反転させるタイミングを判定します。反転処理の横にある `// xdl:12:25` が[ソースの 12 行目](examples/blink/compare/Blink.xdl#L12)の 25 列目を指します。

```systemverilog
lit <= (tick ? (!lit) : lit);  // xdl:12:25
```

`--emit v` は Verilog-2001、`--emit rtlil` はワードレベルの RTLIL、`--emit gates` は汎用ゲートレベルの RTLIL を出力します。ブロック RAM を推論させる場合は、RTL かワードレベルの RTLIL を選んでください。ゲートレベル出力ではメモリが[フリップフロップと論理ゲートに展開されます](docs/stage-101-devices.md)。

### ボードなしで点滅を 1 周期分シミュレーションする

```sh
target/release/xdl examples/blink/compare/Blink.xdl \
  -P CLK_HZ=12 --sim examples/blink/cycle.jsonl
```

短時間で確認するために、入力クロックのパラメータだけを 12 Hz に下げます。点滅周波数は 2 Hz のままなので、3 サイクルごとに LED が反転します。[7 サイクルのテスト](examples/blink/cycle.jsonl)では、1 回目の立ち上がりで同期リセットがかかり、4 回目で点灯、7 回目で消灯します。最終行に `"checked":7` と `"status":"ok"` が表示されれば成功です。

テストの `12` を `13` に変えてみてください。半周期が 3.25 サイクルになるため、コンパイラは[4 行目の除算演算子](examples/blink/compare/Blink.xdl#L4)で `E_DIV` を報告します。これにより、丸めで点滅周波数が変わるのを防げます。

## 次のステップ

- **回路を変更する**：[パラメータ化した加算器](examples/adder/next.xdl) · [クロックとリセット](docs/clocking.md) · [メモリとクロックドメイン間のデータ転送](docs/storage.md)
- **型からビット幅を求める**：[派生定数、`const fn`、`$packed_width`](docs/compile-time.md) で[レコードをバイト境界に揃えます](examples/compile_time/frame.xdl)。
- **プロジェクトを構成する**：`--library-root` で[ソースライブラリ](docs/logical-libraries.md)を、`--extension` で[ベンダー製または自作のプリミティブパッケージ](docs/stage-55.md)を指定します。どちらもソースと同じディレクトリに置いただけでは読み込まれません。
- **エディタや AI と連携する**：[`--session-v1`](docs/development-validation.md#日常操作) でコンパイル結果とシミュレーションの実行計画を再利用し、[ソースマップ](docs/rtl-readability.md)で生成された信号の出所をたどれます。
- **検証結果を読む**：[同じ回路を 4 言語で比較](docs/stage-94.md) · [コンパイルとシミュレーションの性能](docs/stage-100.md) · [大規模設計と候補版の検証](docs/stage-103.md)

## バージョンと利用条件

新しい構文には現在のソースからビルドした `xdl` が必要です。[限定配布版 1.0.1](docs/1.0.1.md) には Linux x86-64 用の静的リンク済み実行ファイルと、[従来の `exact_div` と `bits` を使う例](examples/blink/next.xdl)の 5 サイクルのテストが付属します。開発版では標準ライブラリのコンポーネント名を小文字に統一しました。アップグレードの際は[移行ガイド](docs/stage-103-delivery-upgrade.md)に従い、呼び出し側、ライブラリのルートディレクトリ、ロックファイルを一緒に更新してください。

XDL プロジェクト独自の成果物に関するすべての権利は各権利者に帰属します。利用は非公開リポジトリの現メンバーによる内部利用に限られます。詳しくは[利用範囲と第三者の権利に関する表記](RIGHTS.md)をご覧ください。
