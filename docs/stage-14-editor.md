# 阶段 14 · 格式化与编辑定位

本项落实[工程与编辑](roadmap.md#第-12-至-18-阶段执行顺序)的编辑入口。沿用 Rust 的 `next` 词法和 [V1 诊断](stage-7d2e.md)。不扩展语法、作用域或 IR，保留字的合法性由编译器决定。工程清单由同阶段的 `xumi_tools.project` 读取。

## 预先固定的输入与判据

1. 将 `module M(in x:bit,out y:bit){`、`drive y=x`、`}` 三行排成冒号后和等号两侧各一空格、主体缩进四格，保留换行。检查注释中的 `// 😀 } [`、CRLF、参数、时间单位、三元运算和相邻运算符。第二遍字节不变。拒绝括号不匹配，失败时不得写坏原文。
2. [Blink](../examples/blink/next.xum) 取 `CLK_HZ=18`、`BLINK_HZ=3`，[UART](../examples/uart/UartTx.xum) 连 Fifo2，[LevelBridge](../examples/clocks/level.xum) 使用显式事件，[Pair](../examples/hierarchy/Pair.xum) 连 Lane 和 Counter。打乱缩进和空格再排版。逐文件检查幂等，逐工程对照只剔除源码位置的 IR、关闭来源注释的两种 RTL、前三组已有短测中独立给出的预期。故意将 Blink 的 `!lit` 改成 `lit`，比较器和短测均应报错。
3. 通过保持打开的标准流与实际语言服务器逐包交互。初始化后打开 URI 中含空格、中文和转义符的文档。未保存的错误必须定位到当前版本，在注释中的非 BMP 字符后做增量替换，拒绝拆开代理对、过期版本和半个修改批次。检查整文替换、格式化、文档符号、关闭清空、未知请求、坏包和退出。
4. 显式指定两文件工程。在同名局部量、实例端口和注释之间检查符号归属。改子模块里一处引用为未知名，核对文件、范围、错误码和实例，修复后与冷建一致。关闭缓冲区恢复磁盘，工程外文档独立检查。逐项验证项目脚本不会执行、文件不会被编辑请求改写、编译器不可用不会被当作诊断通过。

## 从仓库根复测

使用 Python 3.11+ 标准库和可信的 Rust 版 Xumi。运行下列命令前先 `cargo build --release --locked`，或将路径换成待测二进制。

```sh
python3 -m xumi_tools.editor fmt examples/blink/next.xum
python3 -m xumi_tools.editor lsp --compiler target/release/xumi
XUMI_EDITOR_COMPILER=target/release/xumi python3 -m unittest discover -s experiments/editor -t .
```

## 用法与范围

`fmt` 从一个文件或标准输入读取 UTF-8，向标准输出写排版后的源码，不覆盖输入。加 `--check` 后不输出源码，格式一致返回 0，需要排版返回 1，读取、编码、括号或词法保护失败返回 2。只调整行内空白和缩进，保留 LF、CRLF、原行数和注释内容，每行重新分词检查。默认每层四空格。格式检查只保证排版约定，语法和电路是否合法还要交给 Rust 检查。

向支持标准流 LSP 的客户端指定仓库根为工作目录，程序用 `python3`，参数按下列命令拆开。编译器路径由启动者明确给出。无 `--project` 时逐文档检查，使用清单时可编辑声明的库和 `.xumt`。示例清单的顶层是 RoundRobinTx。

```sh
python3 -m xumi_tools.editor fmt --check examples/blink/next.xum
python3 -m xumi_tools.editor lsp --compiler target/release/xumi --project experiments/stage14/xumi.toml
```

- 支持 `initialize`、`initialized`、`shutdown`、`exit`，以及 `textDocument/` 下的 `didOpen`、`didChange`、`didClose`、`publishDiagnostics`、`formatting` 和 `documentSymbol`。按 UTF-8 字节数收发 `Content-Length` 包，位置使用从零开始的 UTF-16 单元，区间右端不包含。整文格式化遵守 `insertSpaces` 和 1～16 的 `tabSize`。文档符号列出模块、参数、端口、实例和局部声明，标注模块和具名同步块。它是局部词法索引，残缺代码可能缺项，不提供引用解析、定义跳转或重命名。
- 仅处理本机绝对 `file:` URI。文档版本严格递增，按数组顺序应用一批全量或增量修改，任一范围非法就保留原文并发出日志通知。包头上限 8 KiB，正文上限 16 MiB。坏 JSON 可按下一包恢复，长度不可信时关闭连接并返回非零。
- [显式工程](../experiments/stage14/xumi.toml)在启动时通过 [resolve](../xumi_tools/project/manifest.py) 解析一次，清单变更须重启。编辑工程成员时把所有已打开成员的内存内容与其余成员的磁盘内容放在同一临时目录，使用顶层、参数、库和约束发起一次全新的 `--session-v1` 检查。每次只发布本次顶层可达检查的首错，保留实例、参数和可用的相关位置，修复后清除旧诊断。编译器失败或超过 10 秒给出 `E_EDITOR_CHECK`。关闭成员后按磁盘版本复查其余打开成员。工程之外的单文件独立检查。
- 仅运行启动时指定的可信编译器，客户端和清单不能指定执行命令。编辑路径不执行脚本、激励、仿真、目标工具或工程构建，不验依赖锁和独立包可见性，未接入外部初始化镜像。交付前仍应运行工程构建。当前同步处理，未测大型工程的交互时延或真实编辑器插件。

## 核对结果

预登记 `b297490`，实现 `61a8cad`。在 Python 3.14.4 和冻结的 Rust 版 Xumi 上运行 [12 项测试](../experiments/editor/)，全部通过。编译器 SHA-256 为 `86616c44124b1c0c820d260913182ef73a1aecfe1633dbf60ae38d7e0201af2f`。集成检查使用 `73ef53a` 的清单和 `bddfe04` 的公共工程入口。

| 路径 | 实测与边界 |
| --- | --- |
| [格式化与重放](../experiments/editor/test_format.py) | 排除历史 `step.xum` 和 `clocked.xum` 后，144 份示例逐份通过第二遍字节不变。四个打乱缩进的工程排版前后都用同一组临时源路径，仅移除 IR 源区间的列号后完全相等，保留行号和文件名。关闭来源注释后 SV 和 Verilog-2001 逐字节相同 |
| 行为与故障 | Blink 5 拍、UART 33 拍、LevelBridge 59 个事件，排版前后各 97 项均核对激励中列出的沿前、沿后或事件值。故意删掉 Blink 的取反后 IR 比较失败，短测第 4 拍报错。Pair 只对照 IR 和双 RTL。本次未另做综合或网表重放 |
| [标准流](../experiments/editor/test_server.py) | 独立子进程保持 stdin 打开，验证未保存的字符错误占两个 UTF-16 单元，检查过期、代理对中点、错误批次、包损坏、关闭和重开。子模块出错定位到 `Top.u`，两文档改名后恢复，关闭调用方后重新出现模块错误。首次测试 `8d3e908` 发现消息仍指向临时 `buffer0.xum`，`1ff7bee` 已将其还原到实际调用文件第 3 行第 6 列 |
| 工程与标识符 | 真实三依赖工程打开板级约束，把 `clk` 改为 `missing`，报 `E_TIMING_TARGET`，定位第 0 行 UTF-16 区间 [32, 39)，参数保留 `DIV=3`。恢复后诊断为空。局部 `accept` 触发 `E_NAME`，改为上下文标识符 `rom` 后通过。脚本标记文件未产生，磁盘源码未改写 |
