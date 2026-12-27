# 阶段 14 · 格式化与编辑定位

本项落实[工程与编辑](roadmap.md#第-12-至-18-阶段执行顺序)的编辑入口。沿用 Rust 的 `next` 词法和 [V1 诊断](stage-7d2e.md)。不扩展语法、作用域或 IR，保留字的合法性由编译器决定。工程清单由同阶段的 `xdl_tools.project` 读取。

## 预先固定的输入与判据

1. 将 `module M(in x:bit,out y:bit){`、`drive y=x`、`}` 三行排成冒号后和等号两侧各一空格、主体缩进四格，保留换行。检查注释中的 `// 😀 } [`、CRLF、参数、时间单位、三元运算和相邻运算符。第二遍字节不变。拒绝括号不匹配，失败时不得写坏原文。
2. [Blink](../examples/blink/next.xdl) 取 `CLK_HZ=18`、`BLINK_HZ=3`，[UART](../examples/uart/UartTx.xdl) 连 Fifo2，[LevelBridge](../examples/clocks/level.xdl) 使用显式事件，[Pair](../examples/hierarchy/Pair.xdl) 连 Lane 和 Counter。打乱缩进和空格再排版。逐文件检查幂等，逐工程对照只剔除源码位置的 IR、关闭来源注释的两种 RTL、前三组已有短测中独立给出的预期。故意将 Blink 的 `!lit` 改成 `lit`，比较器和短测均应报错。
3. 通过保持打开的标准流与实际语言服务器逐包交互。初始化后打开 URI 中含空格、中文和转义符的文档。未保存的错误必须定位到当前版本，在注释中的非 BMP 字符后做增量替换，拒绝拆开代理对、过期版本和半个修改批次。检查整文替换、格式化、文档符号、关闭清空、未知请求、坏包和退出。
4. 显式指定两文件工程。在同名局部量、实例端口和注释之间检查符号归属。改子模块里一处引用为未知名，核对文件、范围、错误码和实例，修复后与冷建一致。关闭缓冲区恢复磁盘，工程外文档独立检查。逐项验证项目脚本不会执行、文件不会被编辑请求改写、编译器不可用不会被当作诊断通过。

## 从仓库根复测

使用 Python 3.11+ 标准库和可信的 Rust 版 XDL。运行下列命令前先 `cargo build --release --locked`，或将路径换成待测二进制。

```sh
python3 -m xdl_tools.editor fmt examples/blink/next.xdl
python3 -m xdl_tools.editor lsp --compiler target/release/xdl
XDL_EDITOR_COMPILER=target/release/xdl python3 -m unittest discover -s experiments/editor -t .
```
