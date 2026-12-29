# 使用 XDL 定义和导入库

Rust 默认构建可以读取本地 XDL 源码库。**自己的库和试用标准库使用同一套声明、名字解析和实例机制。** 电脑上只需要 XDL 编译器和源码。对照基线 `986f401`，新增的是源码组织、模块可见性和依赖检查，时钟、端口、参数和状态规则不变。

本页保留相对路径写法。要将调用方与磁盘布局分开，见[逻辑键和局部别名](logical-libraries.md)。两种写法共用下方的库定义，逻辑键由调用工程提供。

## 编译一份完整工程

从仓库根执行。只把顶层传给编译器。

```sh
cargo build --release --locked
target/release/xdl examples/imports/Widen.xdl --sim examples/imports/Widen.jsonl
target/release/xdl examples/imports/AudioMeter.xdl --emit sources
target/release/xdl examples/imports/AudioMeter.xdl --sim examples/imports/AudioMeter.jsonl
target/release/xdl examples/imports/AudioMeter.xdl --emit sv
```

[Widen](../examples/imports/Widen.xdl)只引用[Trial](../experiments/stdlib/trial.xdl)的一个公开模块。[AudioMeter](../examples/imports/AudioMeter.xdl)同时实例化 `Samples.Channel` 和 `Alerts.Channel`，两边还会用到 Trial。调用方无需列出两个 Channel 的实现文件。要看告警清除与新事件同时发生时的行为，可从[完整的三份示例](import-usage.md)入手。

## 从零创建库

在同一个目录建立以下四份文件。新库建议遵循[标准库命名](../stdlib/README.md)，库名、模块名和对应的文件名均采用小写 `snake_case`。语言仍允许其他合法标识符。

```xdl
// blocks.xdl
library blocks {
    export buffer from "buffer.xdl"
    private cell from "cell.xdl"
}
```

```xdl
// cell.xdl
module cell(in d: bit, out q: bit) {
    drive q = !d
}
```

```xdl
// buffer.xdl
module buffer(in d: bit, out q: bit) {
    inst a = cell(d = d)
    inst b = cell(d = a.q)
    drive q = b.q
}
```

```xdl
// top.xdl
import blocks from "blocks.xdl"
module top(in d: bit, out q: bit) {
    inst u = blocks.buffer(d = d)
    drive q = u.q
}
```

执行 `xdl top.xdl --emit v`。两次取反是这里检查层次关系的最小例，综合可能把两次取反都消去。把顶层的 `blocks.buffer` 改为 `blocks.cell` 将在调用处报 `E_VISIBILITY`。

## 作用域与依赖

- 一份文件声明一个库或一个模块。库至少导出一个模块。每项都写 `export` 或 `private`。名称必须和所指文件中的声明一致。每个成员只有一个所属库。仅按路径导入时，声明名是工程内唯一的库身份。按逻辑键导入时，以键区分同名库。
- 每个调用外库的模块都在 `module` 之前写自己的 `import`。限定名只用于模块类型，端口依旧是 `实例名.端口名`。库内部直接用短名引用同库成员，包括私有模块。未导入的库报 `E_IMPORT`，不能借用调用方的导入。库间允许共享依赖，环路报 `E_CYCLE`。
- 旧的 `--lib` 仍可列出全局模块。库成员的短名只在本库查找。包含库声明的工程不能把私有成员用作顶层或通过第二个路径重新公开。可以选公开成员作顶层。可见性用于工程内绑定，不能禁止持有源文件的人在另一个工程里单独使用该文件。
- 双引号内写使用正斜线的相对 `.xdl` 路径，基准为当前声明所在目录。可含空格、非 ASCII 字符、`.` 与 `..`。不处理转义、环境变量或通配符展开，不搜索目录，不下载依赖。导入可以引用相邻目录，仅在可信工程上操作。
- 先读完整可达库清单和所有成员头，按实际实例检查模块体、生成特化并展开硬件。未实例化成员仍要存在且声明正确。要检查所有公开模块体，需分别编译使用它们的顶层及参数组。
- `--emit sources` 输出 `xdl-sources-v1` 清单，列出路径、角色、所属库、可见性和 SHA-256。它可以直接读库声明，只验证文件头和依赖图。`--emit netmap` 还映射四种输出。生成名如 `Trial$$XNarrow$W$10$N$8`，双美元符分隔库与模块，后面是参数和值，RTL 注释继续指回原始文件和行列。

## 工程与工具接口

[工程清单与构建锁](import-project.md)复用 Rust 的来源清单。修改私有实现、未用声明、依赖位置或清单要复查锁与报告。硬件展开缓存按影响范围失效，修改失败后仍可回到上一次成功的工程。[编辑器](import-editor.md)支持格式化、符号与未保存内容的跨文件诊断。

`--session-v1` 每次请求重新取得所需文件。`overlays` 用绝对路径映射到当前 XDL 文本，支持未保存的新文件，只对这次请求有效。它与故障捕获 `capture=true` 互斥。可重放的编译或仿真故障包带上完整导入源，离线重放不读工程目录，`--verify-files` 另查磁盘是否变化。读取依赖失败时无法生成完整快照。

Rust 调用方用 `xdl::project::load_imports` 或 `load_imports_at` 和自己的读取回调补齐路径到源码的映射，交给 `source_manifest` 或 `Project::build`。纯内存接口按逻辑路径判重，不访问文件系统。本地 CLI 另查文件身份，Unix 下包括硬链接。`xdl::compile` 是单源接口，含导入时会指明需要完整工程。

## 验收范围

[七组对照](../experiments/import_usage/README.md)用解释器和 ORC 检查 1,600 个样本与两个反例，另做 72 次综合前后回放。[工程测试](../tests/source_libraries.rs)和[会话测试](../tests/import_session.rs)保留冲突、私有访问、增量失效、恢复和故障重放。当前支持本地源码组合。暂不提供远程注册表、二进制链接或版本求解，库接口的稳定性按[收录规则](stdlib-plan.md)另行评审。
