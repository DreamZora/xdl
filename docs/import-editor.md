# 库导入的格式化与编辑诊断

本项扩展[编辑器入口](stage-14-editor.md)，复用 Rust V1 的导入检查和内存文件覆盖。库文件声明导出与私有成员，普通模块用库名限定实例类型。编辑器保留标识符和引用关系，语义由 Rust 判断。

## 预登记用例

在临时目录准备相邻的 `app` 和 `lib 目录`，`app/Top.xdl` 与 `lib 目录/blocks.xdl` 的核心输入如下。

```xdl
import Blocks from "../lib 目录//blocks.xdl"
module Top(in d: bit, out q: bit) {
    inst u = Blocks.Buffer(d = d)
    drive q = u.q
}
```

```xdl
library Blocks {
    export Buffer from "Buffer.xdl"
    private Leaf from "detail/Leaf.xdl"
}
```

1. 打乱空格后排版两遍。保持双引号内的空格、非 ASCII、`../` 和 `//` 原样，点号两侧无空格。另测注释、路径中的括号、未闭合引号。文档符号列出库、成员、导入名与实例，不能把路径或注释当作声明。
2. 在未关闭 stdin 的真实 LSP 进程中打开顶层。Buffer 实例化 Leaf，在未保存的 Leaf 引入未知引用，诊断必须指向 Leaf 的当前行和版本，修复和关闭后恢复。仅改顶层引用私有成员必须失败。打开独立库清单时，缺文件应由编译器诊断。工程目录不可生成临时源码或改写已有内容。
3. 核对清单、传递导入、非磁盘缓冲区和回切。保留[原十二项回归](../experiments/editor/)，无导入的路径继续检查未保存内容和时序。

## 复测

从可信仓库根执行。使用 Python 3.11+ 和支持导入与 `overlays` 的 Rust 版 XDL。

```sh
XDL_EDITOR_COMPILER=target/release/xdl python3 -m unittest discover -s experiments/editor -t .
```
