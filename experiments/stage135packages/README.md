# 原生扩展任务隔离验收

日常调用从[包任务示例](../../docs/stage-135-packages.md)开始；[乘法](product/README.md)与 [RAM](ram/README.md)各有单独命令。这里的 Python 仅在宿主准备试验目录、注错和核对结果。受测程序通过同一份 `xumi extensions` 入口完成任务。

## 从仓库根复测

需 Linux x86-64、Python 3.11+、bubblewrap、ldd 和本次构建的 `xumi`。以下参数指向实际工具和数据库的安装根；不要使用含空格的临时目录，RAM 镜像名需嵌入 EDA 参数。

- `--ice-root`：`bin/yosys`、同目录 `yosys-abc`、`icepack`，以及 `share/yosys`、`share/nextpnr/ice40` 和 `share/fpga-icestorm/chipdb`。使用 Yosys 0.52 的原版模型。
- `--eda-root`：`bin/iverilog`、`bin/vvp`、`x86_64-linux-gnu/ivl`（Icarus 12.0）、`bin/sta`（OpenSTA 2.0.17）。还需系统 Tcl 8.6。
- `--nextpnr`：关闭 Python 绑定并带 [UP5K DSP 弧](../../docs/stage-53db.md)的 nextpnr-ice40 0.9 成品，支持 HX1K 和 UP5K，构建时指定的数据目录与上面的安装一致。宿主配置好非系统共享库的查找路径。
- `--icestorm`：[固定修订](../stage53db/README.md)的 IceStorm 源码，供宿主按模式逐弧独立计算。`--liberty` 指向 [SG13G2](../sta_probe/ihp/README.md) 三份固定时序库的目录。

```bash
cargo test --locked --test clock_model
python3 -m experiments.stage135packages.isolate \
  --exe target/release/xumi --ice-root "$XUMI_ICE_ROOT" --eda-root "$EDA_ROOT" \
  --nextpnr "$NEXTPNR" --icestorm "$ICESTORM" --liberty "$XUMI_LIBERTY"
```

[验收器](isolate.py)逐组建立无网络、无仓库、无 Python 的临时根。只挂载新工程、显式工具及运行库、模型与器件文件。Icarus 自身的原生预处理流水使用 `/bin/sh`。工具或共享库含 Python 依赖时拒绝运行。未把宿主的 IceStorm 源码、旧实验归档或 Python 参考实现装入受测环境。

核对返回的五组 JSON：

- `io`：原始模型下 Verilog-2005 的冷启动和第一沿为 0，SystemVerilog-2012 为 X；互换预期在首行失败。另验自定义顶层、替换日志、原件恢复和 `--check`。
- `pll`：两份原始工程的全部事件与 [54d 的独立记录](../stage54pll/results.json)一致；同时核对 OpenSTA 的钟、网络及回写。改变倍率、相位、接收样本、沿时刻、引脚、回写和已生成连接后均须失败。
- `product`：无符号和补码的逐弧、逐端点复算，外置流水的实际映射网表回放。核对三种布局、12 ns 负裕量、补码超频拒绝，以及改写路径文件后重验和恢复。宿主额外执行独立 Icarus 测试台。
- `ram`：分别核对硬块、直出门图、位流初值、器件表及实际物理写沿。覆盖漏使能、短总线、错镜像及违例，缺失的保持和 I/O 裕量保留未知。
- `ihp`：每个版本分别检查三角单钟、同步链和双钟预算；拒绝跨版本锁和错角文件。增加一个未用输入和常量输出后，1.2.0 应拒绝，1.3.0 与 1.3.1 必须给出分类证据并保留全部动态端点。
