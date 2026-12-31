# 展开与拓扑生成复测

在仓库根运行。前两条只需 Rust 工具链；最后一条的宿主机使用 Linux x86-64、Python 3.10+、Bubblewrap 和 readelf。也可以直接给最后一条指定静态候选程序。

```sh
cargo test --locked --test generation_cli
cargo build --locked --release
python3 -m experiments.stage131generation target/release/xumi
```

[隔离器](__main__.py)在清空环境且断网的命名空间内只挂载 `/xumi`、只读原始输入、可写输出目录和动态程序所需的系统运行库。宿主机把[历史示例](../stage47a/)及其[显式库](../stdlib/std/queues.xum)拷入输入目录，使用旧实现比对生成文件及坐标，用[独立预期](../stage47a/oracle.py)检查每拍。新例 [window.toml](window.toml) 另用手写位序核对转置和非法编码。

预期输出为 `{"Morph":[76,4684,5],"Deskew":[384,384,384],"ring_after_recovery":2,"window":84}`。非零退出时查第一处诊断或失配样本。产品用法见[生成与反查](../../docs/stage-131-generation.md)。
