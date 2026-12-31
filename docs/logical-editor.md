# 20b · 在编辑器中使用逻辑库

启动时可选择[编译器进程的寿命](stage-90b.md)。最新入口见[选区排版](stage-45fmt.md)与[跨文件定义、引用和重命名预览](stage-47e.md)。

使用支持编译期 `$` 调用的开发版时，请同步更新编辑器工具。旧格式化器会把 `$bits(N)` 拆成 `$ bits(N)`。[新版排版](../experiments/editor/test_format.py)保留整个调用名，`/` 两侧加空格，`//` 仍开始行注释。导入[标准库](../stdlib/README.md)时，`import std.bits` 可直接写 `bits.mask_merge`，原有 `as bit_ops` 也可继续用。[显式别名改名](../experiments/stage47e/test_rename.py)只改声明和限定引用，不能把 `$bits` 当作对应的别名。

## 定位编译期表达式

使用支持[派生常量与编译期函数](compile-time.md)的程序，在 `const K = fit(N)` 上选择 `fit`，即可跳到同模块稍后定义的 `const fn fit`。选择 `$packed_width(Point)` 中的 `Point`，可查本模块的记录、枚举定义及其类型引用。函数形参和局部 `let` 只在各自函数内绑定。`$uint_bits` 等内建调用不跳到同名用户声明。排版保留 `$`、调用名、`->` 和行注释；大纲只在 `const fn = 1` 中列出名为 fn 的常量。

[本地导航](../xumi_tools/editor/constants.py)只索引 Rust 已检查的模块。可以预览派生常量、模块体常量、编译期函数及其局部名字和数据类型的重命名；可覆盖的公开参数名仅支持本模块的定义和引用查询。仍按[原有版本与锁检查](stage-47e.md)在内存中验证整组修改。以下情况不会返回部分修改：

- 未选分支出现同名局部绑定时，无法确定所有值引用的归属，暂不索引这一常量。不要只替换当前生效分支中的名字。
- 已有旧式调用 `bits(N)` 时，把另一个函数改名为 `bits` 可能照样编译，却把输出从 22 改成 34。检查前后引用归属可以拒绝这次修改。若该调用本意是求数值位宽，先改成 `$uint_bits(N)`。

[真实标准流回归](../experiments/editor/test_constant_names.py)覆盖了未保存的 CRLF 文档、同名字段与构造参数、时序声明中的 `hz` 和用户函数 `hz`、分母改为零后撤回。初版曾把声明中的 `fn` 多列一次，误把未展开分支内的局部引用和时序关键字当成待修改处。`0a9f75bb` 修正后，这些反例和原编辑器相关用例共 92 项通过。只查当前工作区，不搜索未打开的外部工程。

```sh
XUMI_EDITOR_COMPILER=target/release/xumi python3 -m unittest experiments.editor.test_constant_names
```

## 逻辑库首次接入的范围

沿用[源码库编辑入口](import-editor.md)的受信工作区、UTF-16 区间和未保存文档处理。支持单段 `import Trial`、多段 `import common.math` 和局部名 `import common.math as M`。映射来自显式参数或工程清单，库成员仍在库文件中按相对路径声明。

## 预登记

1. 同一输入含逻辑导入、路径导入、跨行注释和局部名。格式化后点号紧贴两侧，`as` 两侧一空格，保留路径中的空格，第二遍字节不变。文档符号指向实际使用的局部名，默认指向键的末段。信号名 `as` 保持原义。
2. 从仓库根以 `lsp --library common.math=路径 --library Trial=路径` 启动。实际库声明名可以与末段不同。未保存文档先用 `math.Buffer`，再改成 `M.Buffer`。打开传递依赖，在叶模块制造未知引用并修复，核对实例、文件和当前版本。缺映射和重复键必须拒绝，不能猜测相邻路径。
3. `--project app/xumi.toml` 使用 `[libraries]` 下的 `"common.math" = "../lib/math.xum"`。核对相对清单解析和依赖包本地映射隔离，父工程不能沿用子包独有的键。修改未保存的库声明、关闭和恢复须重新检查受影响顶层，不能写入磁盘。
4. 新编译器重跑原有编辑测试和新增用例。旧编译器单独回归无逻辑导入的编辑、路径库和格式化。

## 从可信仓库根复测

```sh
XUMI_EDITOR_COMPILER=target/release/xumi python3 -m unittest discover -s experiments/editor -t .
```

## 启动方式

Python 3.11+ 标准库和支持 V1 `libraries` 的 Rust 编译器即可。将下列两种启动方式之一交给标准流 LSP 客户端。第一种可单独打开 [Lower.xum](../experiments/logical_project/workspace/low/Lower.xum)，第二种检查[整个 PipeAdd 工程](../experiments/logical_project/workspace/xumi.toml)。

```sh
python3 -m xumi_tools.editor lsp --compiler target/release/xumi \
  --library common.math=experiments/logical_project/workspace/lib/math.xum \
  --library basic.ops=experiments/logical_project/workspace/normal/ops.xum

python3 -m xumi_tools.editor lsp --compiler target/release/xumi \
  --project experiments/logical_project/workspace/xumi.toml
```

- 启动参数中的路径相对于当前目录，各包 `[libraries]` 的路径相对于各自的清单。直接参数可以补充根工程和单开文档的映射，不能覆盖已有键或替依赖包声明键。不同包显式声明同键同路径可以共享。清单在启动时读取，修改后重启服务。
- [编辑器](../xumi_tools/editor/diagnostics.py)根据当前导入关系收集需要复查的调用方。打开的 Xumi 文档通过 `overlays` 提供，磁盘文件保持原样。整个工程链接需要合并各包的键。对可用键少于合并表的包，先通过仅存在内存的无实例模块，把本包入口和本地源作为显式库提交给 Rust，仅传该包自己的键。这样可检查源文件头及传递导入，无需执行工程代码。通过后再检查真实工程顶层。
- 仍按每个调用方报告首错。缺键报 `E_IMPORT`，跨包误用时同时指向应补声明的清单。缺文件报 `E_IO`。命令行重复键或非法映射在启动时以 `E_LIBRARY` 拒绝。未验锁、未下载依赖，工程交付另按[工程入口](logical-project.md)执行。包级检查会增加独立编译器调用，未测大规模编辑时延。

## 验证结果

[新增 11 项](../experiments/editor/test_logical.py)与原 20 项均通过。使用 Python 3.14.4，候选编译器 SHA-256 为 `de6bf6ba02b08fd19013d68a423c994585e5146b51f27696ce9e9b74b8d7f92a`。原版 `f163f4f81ec4898567095dcb112255d43b22291ce9fd4aa846a8453ff7ed13bb` 另用 `XUMI_EDITOR_COMPILER=target/p20/baseline python3 -m unittest experiments.editor.test_format experiments.editor.test_imports experiments.editor.test_server` 复核原 20 项。两个启动示例均通过独立标准流会话打开和关闭。

| 复测 | 结果 |
| --- | --- |
| 文档符号 | `337b19b` 复现缺少末段和别名，`f7101e5` 接入逻辑导入。`4b6d8a5` 复现 `import module as M` 和 `import fields.out as O` 将 `as` 错当声明，`5a337e6` 修复。新旧导入混排幂等 |
| 未保存编辑 | 切换 `math.Buffer` 到 `M.Buffer`，在传递叶引入未知引用，`E_NAME` 定位 `Top.u.v`，修改后清除。新成员仅存在于内存时通过，关闭后恢复缺文件错误，关闭未保存的库声明后恢复成功。无映射时即使相邻目录存在同名文件仍拒绝 |
| 名字与归属 | 两份库及成员声明同名，修改第二份只定位 `Top.v`。重复别名拒绝。把 `module` 作为键并显式起别名，在未保存内容中构造循环，`E_CYCLE` 命中并在恢复后清除。父子包双向越界均拒绝，`9e58f37` 指明对应清单 |
| 真实工程 | [共享算术库](../experiments/logical_project/workspace/lib/math.xum)由两个包分别导入。只改 `normal/Add.xum` 的操作数，首错位于 `PipeAdd.narrow.op.add.cell`，相关位置指向 `lib/Leaf.xum`。恢复后清空 |
