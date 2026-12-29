# 快速上手

以下命令在解压目录执行。编译和解释仿真共用一个程序。使用现有工程前请先读 [升级说明](CHANGES.md)。

## 编译、仿真与定位

```sh
./xdl --version
./xdl examples/blink/next.xdl -P CLK_HZ=6 --sim examples/blink/short.jsonl
./xdl examples/native/BlockFold.xdl --sim examples/native/short.jsonl
./xdl examples/std/LimitStage.xdl --library-root stdlib --sim examples/std/short.jsonl
```

应显示 `xdl 1.0.1`，三个例子依次核对 5、6、10 个样本。去掉 `-P CLK_HZ=6` 后，Blink 应在第 4 个样本的沿后报告 led 不符。恢复参数后再生成四种产物，Verilog 和 SystemVerilog 注释标出对应的 XDL 源码位置。

```sh
for kind in v sv rtlil gates netmap
do
    ./xdl examples/blink/next.xdl -P CLK_HZ=6 --emit "$kind" -o "Blink.$kind"
done
./xdl examples/blink/next.xdl -P CLK_HZ=6 --verify-map Blink.netmap \
  --verify-v Blink.v --verify-sv Blink.sv --verify-rtlil Blink.rtlil --verify-gates Blink.gates
./xdl examples/stage61/EventMeter.xdl --lib examples/stage61/Toggle.xdl \
  --timing examples/stage63/budgets.xdlt --emit timing
```

最后一条命令检查两个时钟和同步复位的约束，未执行静态时序分析。

## 工程内的库

`examples/user/Use.xdl` 通过 `import demo.logic as L` 选择库。目录根下的 `demo/logic.xdl` 显式导出同目录的 `Probe.xdl`。以下仿真核对两个样本。去掉根目录选项会报告 `E_IMPORT`。把 Probe.xdl 第二行的 `a` 改成 `missing` 应报告 `E_NAME`，修复后重跑。

```sh
./xdl examples/user/Use.xdl --library-root examples/user/libs --sim examples/user/short.jsonl
./xdl examples/user/Use.xdl --library-root examples/user/libs --emit sources
```

## 自定义扩展

```sh
pkg=examples/stage54bind/local
top=examples/stage54bind/Bank.xdl
./xdl --extension "$pkg" --emit extension-lock -o bank.lock
./xdl "$top" --extension "$pkg" --extension-lock bank.lock --sim examples/stage54bind/short.jsonl
./xdl "$top" --extension "$pkg" --extension-lock bank.lock --device lab --emit sv -o Bank.sv
./xdl "$top" --extension "$pkg" --extension-lock bank.lock --device lab --emit binding
```

行为仿真核对四个样本。`LabReg` 与 `LabGate` 是用户自定义单元。绑定报告列出源码、引脚与文件摘要。修改 `local/LabReg.v` 后，使用原锁会报告 `E_LOCK`。恢复模型后原锁仍可使用。确认并接受有意的依赖改动后，再在副本中生成新锁。
