# 20b · 在编辑器中使用逻辑库

沿用[源码库编辑入口](import-editor.md)的受信工作区、UTF-16 区间和未保存文档处理。支持单段 `import Trial`、多段 `import common.math` 和局部名 `import common.math as M`。映射来自显式参数或工程清单，库成员仍在库文件中按相对路径声明。

## 预登记

1. 同一输入含逻辑导入、路径导入、跨行注释和局部名。格式化后点号紧贴两侧，`as` 两侧一空格，保留路径中的空格，第二遍字节不变。文档符号指向实际使用的局部名，默认指向键的末段。信号名 `as` 保持原义。
2. 从仓库根以 `lsp --library common.math=路径 --library Trial=路径` 启动。实际库声明名可以与末段不同。未保存文档先用 `math.Buffer`，再改成 `M.Buffer`。打开传递依赖，在叶模块制造未知引用并修复，核对实例、文件和当前版本。缺映射和重复键必须拒绝，不能猜测相邻路径。
3. `--project app/xdl.toml` 使用 `[libraries]` 下的 `"common.math" = "../lib/math.xdl"`。核对相对清单解析和依赖包本地映射隔离，父工程不能沿用子包独有的键。修改未保存的库声明、关闭和恢复须重新检查受影响顶层，不能写入磁盘。
4. 新编译器重跑原有编辑测试和新增用例。旧编译器单独回归无逻辑导入的编辑、路径库和格式化。

## 从可信仓库根复测

```sh
XDL_EDITOR_COMPILER=target/release/xdl python3 -m unittest discover -s experiments/editor -t .
```
