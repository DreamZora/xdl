# 库导入的格式化与编辑诊断

本项扩展[编辑器入口](stage-14-editor.md)，复用 Rust V1 的导入检查和内存文件覆盖。库文件声明导出与私有成员，普通模块用库名限定实例类型。编辑器保留标识符和引用关系，语义由 Rust 判断。

## 预登记用例

在临时目录准备相邻的 `app` 和 `lib 目录`，`app/Top.xum` 与 `lib 目录/blocks.xum` 的核心输入如下。

```xumi
import Blocks from "../lib 目录//blocks.xum"
module Top(in d: bit, out q: bit) {
    inst u = Blocks.Buffer(d = d)
    drive q = u.q
}
```

```xumi
library Blocks {
    export Buffer from "Buffer.xum"
    private Leaf from "detail/Leaf.xum"
}
```

1. 打乱空格后排版两遍。保持双引号内的空格、非 ASCII、`../` 和 `//` 原样，点号两侧无空格。另测注释、路径中的括号、未闭合引号。文档符号列出库、成员、导入名与实例，不能把路径或注释当作声明。
2. 在未关闭 stdin 的真实 LSP 进程中打开顶层。Buffer 实例化 Leaf，在未保存的 Leaf 引入未知引用，诊断必须指向 Leaf 的当前行和版本，修复和关闭后恢复。仅改顶层引用私有成员必须失败。打开独立库清单时，缺文件应由编译器诊断。工程目录不可生成临时源码或改写已有内容。
3. 核对清单、传递导入、非磁盘缓冲区和回切。保留[原十二项回归](../experiments/editor/)，无导入的路径继续检查未保存内容和时序。

## 复测

从可信仓库根执行。使用 Python 3.11+ 和支持导入与 `overlays` 的 Rust 版 Xumi。

```sh
XUMI_EDITOR_COMPILER=target/release/xumi python3 -m unittest discover -s experiments/editor -t .
```

## 实际入口与边界

**只在可信工作区启动。** 导入路径相对写出它的文件，可以借助 `../` 引用工程目录之外的源码。客户端传本机绝对 `file:` URI。编译器由启动者选择，LSP 仅调用其 `--session-v1` 检查，不执行工程脚本、激励、仿真或目标工具。启动时可另加 `--project xumi.toml`。清单变化后仍需重启。

```sh
python3 -m xumi_tools.editor fmt examples/imports/alerts.xum
python3 -m xumi_tools.editor lsp --compiler target/release/xumi
```

- [排版和文档符号](../xumi_tools/editor/syntax.py)按行识别整段引号路径及外部注释。保留路径拼法，未闭合的引号会中止格式化。符号列表包含库名、导入名、导出与私有成员。进入模块体后，`library`、`export` 等词仍可当作普通名称。
- [诊断](../xumi_tools/editor/diagnostics.py)用文件头确定哪些调用者需要重新检查，库身份、可见性、类型和展开由 Rust 决定。未保存的 Xumi 内容通过绝对路径 `overlays` 覆盖，每次检查重建当前导入关系。未打开的文件从原位置读取，不把自动发现的成员写成 `--lib`。无导入工程以及 `.xumt` 仍使用临时快照。诊断位置按当前文档换算为 UTF-16，缺文件时定位到相应引用路径。
- 无显式清单时，先打开实际顶层，再编辑其成员即可查看实例上下文。独立打开库声明时，编辑器会在同目录构造一个仅存在于内存的调用方，只导入库，不实例化成员。这一路能检查声明和成员文件头，不能覆盖所有未实例化模块体。单开成员不会从目录反推所属库。每个受影响的顶层只发布编译器首错。未测试符号链接别名、外部文件监听或不同 IDE 插件的行为。

## 实测

预登记 `ccb5872`，`bbbdc5e` 复现原格式器在引号内插入空格和误截断注释。修复和接入见 `60d084b`、`535dd2f`，[测试](../experiments/editor/test_imports.py)见 `44956f4`。Python 3.14.4 搭配导入候选版（SHA-256 `7d2cd68c56ea712f21c49499e3cb8484bb7b25c957412dfca2d89fc3a70c0cf4`）通过 20 项。用[原冻结版](stage-14-editor.md#核对结果)单独运行 `python3 -m unittest experiments.editor.test_server experiments.editor.test_format` 也通过原 12 项，均通过 `XUMI_EDITOR_COMPILER` 指定对应程序。

| 检查 | 观察 |
| --- | --- |
| 语法和编译 | 除两种历史写法外，152 份示例第二遍排版不变。对 [AudioMeter](../examples/imports/AudioMeter.xum) 用 `--emit sources` 列出的 15 份文件逐一排版，独立进程对照原件与内存覆盖版。只移除源列号后的 IR 相等，关闭源码注释后的 SV 和 Verilog-2001 相等 |
| 标准流往返 | 未保存的 Leaf 触发 `E_NAME`，定位 `Top.u.v`。直接访问私有成员报 `E_VISIBILITY`。独立库清单内的 `"💡/gone.xum"` 缺失时报 `E_IO`，落在第 2 行 UTF-16 区间 [22, 35)。传递导入的 Leaf 仅存在于内存时可以修复，关闭后重新报缺文件。时序约束只改内存也能发现错误和恢复 |
| 共享成员 | 在 [Flags](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/imports/alerts/detail/Flags.xdl) 注入错误，同时定位 `AlarmPanel.supply.flags`（W=4）与 `AudioMeter.meter.flags`（W=2）。关闭 AlarmPanel 后只保留后一项，修复后清空 |
