# XDL

[简体中文](README.md) · [繁體中文](README.zh-TW.md) · [English](README.en.md) · **日本語**

**XDL は、パラメータで回路を構成できる独立したハードウェア記述言語です。** 設計のチェックからシミュレーション、合成可能な RTL や汎用ゲートレベルネットリストの直接生成まで、`xdl` ひとつで行えます。

[文法](docs/syntax.md) · [標準ライブラリ](stdlib/README.md) · [サンプル](examples/) · [ロードマップ](docs/roadmap.md) · [1.0.1 をダウンロード](docs/1.0.1.md)

## なぜ XDL を作ったのか

XDL の目標は、設計者と AI が回路を変更してから動作を確認するまでの時間を短くすることです。LED の点滅周波数を変えるだけでも、**何クロック目で LED が反転するのか、生成された RTL がソースのどの行に対応するのか**を確かめられることが重要です。

XDL は、ひとつの記述からパラメータの異なる回路を生成するという [Chisel や SpinalHDL](docs/hdl-lessons.md) の考え方を取り入れ、ビット幅、クロックエッジ、状態の更新を HDL 自体で記述できるようにしました。コンパイラとシミュレータは同じハードウェアモデルを使います。1 行書き換えたら、すぐに同じ入力で再実行し、最初に期待値と異なった信号からソースの該当箇所をたどれます。

## まずは Lチカ：Blink

**50 MHz** の入力クロックを分周して、LED を **2 Hz** で点滅させます。点滅の 1 周期は 25,000,000 クロックで、点灯と消灯がそれぞれ 250 ms です。つまり **12,500,000** クロックごとに LED を反転させます。

![リセット解除後、250 ms と 750 ms で点灯し、500 ms と 1000 ms で消灯](examples/blink/cycle.svg)

[Blink モジュール](examples/blink/next.xdl)の `BLINK_HZ` の既定値を `2` にした例です。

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

`tick` は LED を反転させる条件で、クロックは `clk` だけです。2 つの `next` はどちらも立ち上がり直前の値を参照し、同じエッジでレジスタを更新します。`drive` は `lit` の現在値を出力ピンに接続するので、余分な 1 サイクルの遅延は生じません。

## RTL とネットリストを生成する

リポジトリのルートで Rust と Cargo を使ってビルドします。ビルド後は、通常の XDL プロジェクトのコンパイルとインタプリタによるシミュレーションに Scala、Python、外部シミュレータは不要です。

リポジトリ内のサンプルは既定値が 1 Hz です。`-P` で上記の値を指定すれば、ファイルを編集せずに試せます。

```sh
cargo build --release --locked --bin xdl
target/release/xdl examples/blink/next.xdl \
  -P CLK_HZ=50_000_000 -P BLINK_HZ=2 --emit sv
```

0 から 12,499,999 まで数えるカウンタの幅は 24 ビットです。生成された SystemVerilog では、反転処理の横にある `// xdl:12:25` が[ソースの 12 行目](examples/blink/next.xdl#L12)の 25 列目を指します。

```systemverilog
lit <= (tick ? (!lit) : lit);  // xdl:12:25
```

`--emit v` は Verilog-2001、`--emit rtlil` はワードレベルの RTLIL、`--emit gates` は汎用ゲートレベルの RTLIL を出力します。ブロック RAM を推論させる場合は、RTL かワードレベルの RTLIL を選んでください。ゲートレベル出力ではメモリが[フリップフロップと論理ゲートに展開されます](docs/stage-101-devices.md)。

### ボードなしで点滅を 1 周期分シミュレーションする

```sh
target/release/xdl examples/blink/next.xdl \
  -P CLK_HZ=12 -P BLINK_HZ=2 --sim examples/blink/cycle.jsonl
```

短時間で確認するために、入力クロックのパラメータだけを 12 Hz に下げます。点滅周波数は 2 Hz のままなので、3 サイクルごとに LED が反転します。[7 サイクルのテスト](examples/blink/cycle.jsonl)では、1 回目の立ち上がりで同期リセットがかかり、4 回目で点灯、7 回目で消灯します。最終行に `"checked":7` と `"status":"ok"` が表示されれば成功です。

テストの `12` を `13` に変えてみてください。半周期が 3.25 サイクルになるため、[4 行目](examples/blink/next.xdl#L4)の `exact_div` が `E_DIV` を返します。端数の切り捨てで意図せず点滅周波数が変わるのを防げます。

## 同じ Lチカを 4 言語で書き比べる

どの実装もクロックの立ち上がりで動作し、アクティブ High の同期リセットを使います。50 MHz で各サイクルを検証したところ、いずれもリセット解除後 **12,500,000** 回目の立ち上がりで点灯し、**25,000,000** 回目で消灯しました。言語名をクリックするとモジュール全体を読めます。

| 言語 | カウンタのビット幅 | 反転または保持 |
| --- | --- | --- |
| [XDL](examples/blink/next.xdl) | `bits(HALF - 1)` | `next lit = tick ? !lit : lit` |
| [SystemVerilog](examples/blink/compare/Blink.sv) | `HALF > 1 ? $clog2(HALF) : 1` | `if (tick) lit <= !lit;` |
| [Chisel](examples/blink/compare/Chisel.scala) | `log2Ceil(half).max(1)` | `when(tick) { lit := !lit }` |
| [SpinalHDL](examples/blink/compare/SpinalHDL.scala) | `log2Up(half).max(1)` | `when(tick) { lit := !lit }` |

XDL 以外の 3 つの実装では、条件が成立しなければレジスタは暗黙に値を保持します。XDL では反転と保持をひとつの `next` 式に書きます。この 1 行を読めば、リセット時を除いて `lit` がいつ変わり、いつ変わらないかがわかります。

## 次のステップ

- **回路を変更する**：[パラメータ化した加算器](examples/adder/next.xdl) · [クロックとリセット](docs/clocking.md) · [メモリとクロックドメイン間のデータ転送](docs/storage.md)
- **プロジェクトを構成する**：`--library-root` で[ソースライブラリ](docs/logical-libraries.md)を、`--extension` で[ベンダー製または自作のプリミティブパッケージ](docs/stage-55.md)を指定します。どちらもソースと同じディレクトリに置いただけでは読み込まれません。
- **エディタや AI と連携する**：[`--session-v1`](docs/development-validation.md#日常操作) でコンパイル結果とシミュレーションの実行計画を再利用し、[ソースマップ](docs/rtl-readability.md)で生成された信号の出所をたどれます。
- **検証結果を読む**：[同じ回路を 4 言語で比較](docs/stage-94.md) · [コンパイルとシミュレーションの性能](docs/stage-100.md) · [大規模設計と候補版の検証](docs/stage-103.md)

## バージョンと利用条件

上の 7 サイクルの例は、このリポジトリの現行ソースを使います。[限定配布版 1.0.1](docs/1.0.1.md) には Linux x86-64 用の静的リンク済み実行ファイルと 5 サイクルの短いテストが付属します。開発版では標準ライブラリのコンポーネント名を小文字に統一しました。アップグレードの際は[移行ガイド](docs/stage-103-delivery-upgrade.md)に従い、呼び出し側、ライブラリのルートディレクトリ、ロックファイルを一緒に更新してください。

XDL プロジェクト独自の成果物に関するすべての権利は各権利者に帰属します。利用は非公開リポジトリの現メンバーによる内部利用に限られます。詳しくは[利用範囲と第三者の権利に関する表記](RIGHTS.md)をご覧ください。
