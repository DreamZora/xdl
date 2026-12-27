# 多时钟交付复测

从仓库根执行。离线检查需要 Python 3.10+，只用标准库。完整回放另需 Rust、Icarus 与 Yosys。归档采用 Python 3.14.4、Icarus 12.0 和 Yosys 0.52。工具版本和编译器摘要见[记录](results.json)。

```sh
python3 -m unittest discover -s experiments/stage8c -t .
cargo build --release --locked --bin xdl --target-dir target/stage8c/final
python3 -m experiments.stage8c --compiler target/stage8c/final/release/xdl --quick
python3 -m experiments.stage8c --compiler target/stage8c/final/release/xdl --jobs 4 --json target/stage8c/full.json
```

- 短测在定向输入后每组只交付 `2 × D` 项。保留 Rust 逐事件、逐位、故障和编译拒绝，不调用 Icarus 和 Yosys。默认完整，`--jobs` 默认 1。未给 `--compiler` 用 `target/release/xdl`。
- [清单](./__init__.py)给出顶层、库、实例、参数、位宽与引脚。[独立参考](oracle.py)先生成完整输入和预期。[解释器检查](simulation.py)复制源码到隔离目录，调用编译器时清空 PATH。显式电平、完整预期、批大小 127，保留第一处差异前的全部正确事件。另测无复位上电、隐式单沿和 ORC 拒绝。
- [硬件检查](hardware.py)从四个单独输出和 netmap 检查源文件、时钟、复位与输出摘要，再由 Yosys 分别读入。两种 RTL 各用本语言解析并直接重放。两种 IL 由 Yosys 写回 Verilog 重放。每条路径另从同一输入做 `synth -flatten -noabc` 后重放。检查 [raw 和 mapped 连接](structure.py)。[测试台](bench.py)只接收输入，每次同时赋全部信号、延迟一个仿真单位后采样全部输出，行数、位宽或已知性错误均失败。
- [离线测试](test_archive.py)复算轨迹、源码摘要、首差与覆盖清单，不能代替重跑编译器。归档中的事件号从 1 起算。源码只改各临时目录副本。每个故障重放至指定首差，命令失败、截断或任意其他差异均视为试验失败。

[判据、结果与边界](../../docs/stage-8c.md)
