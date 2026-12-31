# 52 编辑器回归

从仓库根运行。第一条命令离线检查排版和选区、声明位置、模板引用、归档的输入及逐拍结果。

```sh
python3 -m unittest discover -s experiments/stage52editor -t .
cargo build --locked --release --features experimental-native
python3 -m experiments.stage52editor --compiler target/release/xumi --compare
```

完整复测在临时目录中改写副本。以纯函数 `Pick` 的 64 对穷举输入、[两个公开工程](../stage52public) 的六种配置，共 1,970 组采样核对排版前后的解释执行和独立预期。每组先用新进程启动 V1，再运行两次 `editor fmt --write` 并重新启动 V1。保持行界、令牌和注释，第二次写回不变。要求源码位置确有变化，IR 与 timing 只忽略列号。关闭源码注释的双 RTL、RTLIL 和门级输出逐项相同。

在同一版本的编辑器内用 Rust 工程图核对两层循环产生的 4 个实例。每个实例有独立的边，模板调用只出现一次。预览更改模块名涉及定义、导出与调用共 3 处，更改别名涉及导入与调用共 2 处。未选中分支、零次循环中存在待改名引用或可能被新名字捕获的引用时，整组拒绝。所有预览都核对磁盘和编辑缓冲区未变动。

`--compare` 复核 [results.json](results.json) 中除编译器文件摘要外的所有内容。单项候选可分别用 `--functions-only` 或 `--generate-only` 运行，不加 `--compare`。符号大纲按源码收集局部声明，会列出两个分支。跳转和安全重命名的范围仍是编译器实际绑定的模块及文件内显式逻辑导入别名。
