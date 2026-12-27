# XDL 本地试用包

供 x86-64 Linux 本机验收。解包后从本目录执行。编译器可单独复制使用，默认使用解释器。所用修订、构建工具与文件摘要见 `manifest.json`。未包含 LLVM ORC、局部类型试验、工程工具、外部综合器和时序库。

```sh
./xdl examples/blink/next.xdl -P CLK_HZ=6 --sim examples/blink/short.jsonl
./xdl examples/blink/next.xdl --emit sv
./xdl stdlib/examples/LimitStage.xdl --lib stdlib/trial/XNarrow.xdl \
  --lib stdlib/trial/XStored.xdl --lib stdlib/trial/XExtend.xdl \
  --sim stdlib/examples/short.jsonl
```

第一例运行五拍，第 4 拍亮，第 5 拍复位。去掉 `-P CLK_HZ=6` 可复现第 4 拍首差。第二条命令按默认参数输出 SystemVerilog，换用 `v`、`rtlil` 或 `gates` 选择另外三种格式。末例在窄化后缓冲，检查十拍，含背压与同拍替换。试用库模块通过 `--lib` 显式接入。接口尚未稳定，完整约定见对应源码修订的 `stdlib/README.md`。
