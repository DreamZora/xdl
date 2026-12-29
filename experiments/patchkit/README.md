# XDL 1.0.1

这是面向 Linux x86-64 的私有发行包。只向 DreamZora/xdl 的现有仓库成员提供。项目自有内容保留所有权利。先核对受信发行记录中的 SHA-256，再解压到空目录。已有工程请先看 [CHANGES.md](CHANGES.md)，有两个默认位宽发生变化。

- [START.md](START.md) 介绍仿真、四种输出、源码映射和工程自定义库。
- [LIBRARIES.md](LIBRARIES.md) 列出标准库的三个组件和全部 20 组有效参数。
- [SUPPORT.md](SUPPORT.md) 列出支持范围和可选工具。
- [RIGHTS.md](RIGHTS.md) 说明使用范围。第三方材料保留各自条款，告知、相关源材料和重新链接说明在同版本配套归档。

`release.json` 记录版本、源码修订、构建特性、目标、Rust 版本、依赖锁摘要及包内其余文件的 SHA-256。`dependencies.json` 列出目标平台的 Cargo 构建依赖。核心程序 `xdl` 已静态链接。使用工程库和扩展时显式传入各自的根目录。
