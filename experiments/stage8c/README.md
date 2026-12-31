# 多时钟交付复测

从仓库根执行。离线检查需要 Python 3.10+，只用标准库。完整回放另需 Rust、Icarus 与 Yosys。归档采用 Python 3.14.4、Icarus 12.0 和 Yosys 0.52。工具版本和编译器摘要见[记录](results.json)。

```sh
python3 -m unittest discover -s experiments/stage8c -t .
cargo build --release --locked --bin xumi --target-dir target/stage8c/final
python3 -m experiments.stage8c --compiler target/stage8c/final/release/xumi --quick
python3 -m experiments.stage8c --compiler target/stage8c/final/release/xumi --jobs 4 --json target/stage8c/full.json
```

- 短测在定向输入后每组只交付 `2 × D` 项。保留 Rust 逐事件、逐位、故障和编译拒绝，不调用 Icarus 和 Yosys。默认完整，`--jobs` 默认 1。未给 `--compiler` 用 `target/release/xumi`。
- [清单](./__init__.py)给出顶层、库、实例、参数、位宽与引脚。[独立参考](oracle.py)先生成完整输入和预期。[解释器检查](simulation.py)复制源码到隔离目录，调用编译器时清空 PATH。显式电平、完整预期、批大小 127，保留第一处差异前的全部正确事件。另测无复位上电、隐式单沿和 ORC 拒绝。
- [硬件检查](hardware.py)从四个单独输出和 netmap 检查源文件、时钟、复位与输出摘要，再由 Yosys 分别读入。两种 RTL 各用本语言解析并直接重放。两种 IL 由 Yosys 写回 Verilog 重放。每条路径另从同一输入做 `synth -flatten -noabc` 后重放。检查 [raw 和 mapped 连接](structure.py)。[测试台](bench.py)只接收输入，每次同时赋全部信号、延迟一个仿真单位后采样全部输出，行数、位宽或已知性错误均失败。
- [离线测试](test_archive.py)复算轨迹、源码摘要、首差与覆盖清单，不能代替重跑编译器。归档中的事件号从 1 起算。源码只改各临时目录副本。每个故障重放至指定首差，命令失败、截断或任意其他差异均视为试验失败。

[判据、结果与边界](../../docs/stage-8c.md)

## 复位断言与写沿重合

```sh
python3 -m experiments.stage8c.memory --compiler target/stage8c/final/release/xumi
```

[存储回归](memory.py) 独立运行，覆盖顶层和子模块、上升沿和下降沿、两种复位极性以及整字写 RAM、掩码写 RAM 和组合 ROM，共 24 组。每组核对普通和逐位事件、四种输出综合前后、释放链接线及写口复位映射。RAM 第 9 个事件在写沿断言复位，旧值 42 应保持，之后两个释放沿仍禁止写入。修复前该事件会错写 92。组合 ROM 在首次有效沿之前无需复位，修复前第 2 个事件报 `E_UNINITIALIZED`。

存储测试台在同一仿真时刻先驱动复位、地址与数据，再用 `#0` 送时钟沿。组合写使能有机会稳定，释放链的非阻塞更新仍在该沿之后提交。将复位和时钟放在同一个阻塞赋值里可能引起零延迟门网表的调度竞争。本测试不验证器件的建立、保持、恢复或移除时间。
