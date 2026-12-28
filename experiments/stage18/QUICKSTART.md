# XDL 本地试用包

供 x86-64 Linux 本机验收。解包后从本目录执行。编译器可单独复制使用，默认使用解释器。所用修订、构建工具与文件摘要见 `manifest.json`。默认启用局部类型、定宽移位、位串重复、全积、记录、枚举、组合函数、静态生成和方向接口。未包含 LLVM ORC、工程工具、外部综合器和时序库。

```sh
./xdl examples/blink/next.xdl -P CLK_HZ=6 --sim examples/blink/short.jsonl
./xdl examples/blink/next.xdl --emit sv
./xdl examples/native/BlockFold.xdl --sim examples/native/short.jsonl
./xdl examples/native/CountTop.xdl --library std.coding=stdlib/native/coding.xdl --sim examples/native/count.jsonl
./xdl examples/imports/Widen.xdl --sim examples/imports/Widen.jsonl
./xdl examples/imports/AudioMeter.xdl --emit sources
./xdl examples/imports/AudioMeter.xdl --sim examples/imports/AudioMeter.jsonl
./xdl examples/std/GrantPair.xdl --library std.arb=stdlib/std/arb.xdl \
  --library std.flow=stdlib/std/flow.xdl --sim examples/std/GrantPair.jsonl
./xdl examples/word_view/ProductView.xdl --library std.words=stdlib/std/words.xdl \
  --sim examples/word_view/short.jsonl
./xdl stdlib/examples/LimitStage.xdl --lib stdlib/trial/XNarrow.xdl \
  --lib stdlib/trial/XStored.xdl --lib stdlib/trial/XExtend.xdl \
  --sim stdlib/examples/short.jsonl
```

第一例运行五拍，第 4 拍亮，第 5 拍复位。去掉 `-P CLK_HZ=6` 可复现第 4 拍首差。第二条命令按默认参数输出 SystemVerilog，换用 `v`、`rtlil` 或 `gates` 选择另外三种格式。Widen 从 `stdlib/trial.xdl` 导入 Trial 并做符号扩展。AudioMeter 同时调用两个自定义库里的 Channel。可对照 `examples/imports/alerts.xdl` 和 `examples/imports/samples.xdl` 查看公开成员与私有实现。路径相对于写下声明的文件。

GrantPair 通过逻辑名导入两份库，`std.flow` 在该文件中简称为 `F`。将 `--sim examples/std/GrantPair.jsonl` 换成 `--emit sources` 可查每条绑定。命令行指定的入口相对当前工作目录计算，库中成员相对库声明文件计算。省去任意一个映射会触发 `E_IMPORT`。不自动查找或下载库。

ProductView 先将两个四位数相乘，再按输入模式减半并用 `XWindow` 读写三位字段。偏移大于 5 时保持缩放值，返回 `valid=0`。库随包分为 14 组，由调用者显式绑定。

末例在窄化后缓冲，检查十拍，含背压与同拍替换。试用库模块通过 `--lib` 显式接入。接口尚未稳定，完整约定见对应源码修订的 `stdlib/README.md`。
