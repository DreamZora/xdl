# 第 133 阶段：外部 IP 接入复验

直接使用见[按实例替换](../../docs/stage-133.md)。下面的 Python 只在宿主生成独立激励、隔离进程和核对交付物。先从仓库根构建候选 `xumi`：

```sh
cargo test --locked --test rtl_ip --test extension_scope --test extension_session --test extension_binding
python3 -m experiments.stage133 target/release/xumi
python3 experiments/stage133/hold/check.py target/release/xumi
```

[隔离入口](__main__.py)在 Linux 上使用 Python 3.10+、bwrap、ldd、Yosys 及 Icarus。两套 EDA 需在宿主 PATH 中，由验收器显式传入文件。这里采用 Debian x86-64 的目录布局：`yosys-abc` 与 `yosys` 同目录，`techmap.v` 在同一前缀的 `share/yosys/`，Icarus 依赖见[挂载清单](../stage133bind/sandbox.py)。每个进程断网、清空环境，只挂载候选程序、工作输入输出、显式 EDA 及必要运行库，不挂载 Python、仓库或包缓存。

## 候选实测

`dadd5945` 的 IP 工具，共用进程驱动和 `ff648c7f` 的向量类型，`target/debug/xumi`，Yosys 0.52、Icarus 12.0。

- [Blink](blink.toml) 无模型及同名 Xumi 模型各通过 7 拍。缺工具、缺模型、反沿、覆盖已有输出、参数截断均拒绝。
- [两路监测器](hold/README.md)先按同一特化选右路，改动已锁文件被拒；还原后通过[八拍](short.jsonl)，逐脚读回替换后调用点的位置和实际引脚。
- [补码中值滤波与报文计数](../stage120/public/README.md)在 1、3、9、65 位各运行一次，分别通过 770 组和 448 拍。3 位时复用原 12 项故障的独立判据，逐项检出并恢复。旧命令和旧编译器不参与执行。
- [保留题](hold/README.md)另用独立测试台重读交付文件并钳零外部 IP，确认两个共享中间层实例没有一起被替换。
