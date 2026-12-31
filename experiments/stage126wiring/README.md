# 原生接线与布局复测

从仓库根运行。用户命令见[接线来源与位段布局](../../docs/stage-126-wiring.md)，不需要 Python 或外部综合器。

```sh
cargo test --locked --test wiring_cli
cargo test --locked --bin xumi wiring
cargo build --locked --release
python3 -m experiments.stage126wiring target/release/xumi
```

[验收器](__main__.py)在 Linux x86-64 宿主使用 Python 3.10+、标准库和 Bubblewrap。每次通过 [isolated_run](../iteration/standalone.py) 清空环境、隔离网络，只挂载本次构建、基础运行库和临时输入目录。旧 Python 命令只在宿主读同一份相对路径输入，比较完整 JSON、生成源码和错接定位。

- [视频](../stage12d/video.json)、[流水线](../stage92/wiring/pipeline.json)、[双通道](../stage106/ports/pair.json)、[工位](../stage106/inspection.json)、[数组采样](readout.json)、[泛型队列](queue.json)与 ROM 分别查 32、16、12、2、8、6、1 项。漏传库或镜像、换轴、改错别名或反向就绪、交叉合同套直连工程，都要非零退出且不输出部分结果。修复后重查。双通道另以[逐拍预期](../stage106/ports/__main__.py)分别核对直连、别名错接及就绪错接，每种 24 拍。
- `Pixel`、`Patch`、`Address`、`Data` 对照[独立向量](../stage12d/layouts.py)分别检查 17、74、34、34 组。重复 JSON 键和重叠位段须拒绝，改回合法布局后重新生成的内容不变。
- 需要核对硬件时在最后一条命令后加 `--hardware`。宿主须提供 Yosys；分别从两种 RTL 和两级 RTLIL 综合，检查每一位的直连及掩码常量，拒绝多余单元。隔离内的用户操作不启动 Yosys。
