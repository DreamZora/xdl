# 自定义库使用验收

基线 `986f401`。预先固定两个公开例的预期和故障位置。面向使用者检查文件式导入，不把示例库名、模块名或领域规则加入编译器。

| 顶层 | 结构与正常行为 | 否决条件 |
| --- | --- | --- |
| AlarmPanel | 两个同参数 Alerts.Channel 分别保存电源与温度告警。逐位写一清零，硬件再次置位优先，同步复位优先于两者 | 两实例窜值、清零抢赢或复位未清空。将私有状态改为只保持应在第 2 拍沿后检出 |
| AudioMeter | Samples.Channel 限幅并暂存补码样本，Alerts.Channel 记录已交付的正负削波。两库各有私有部件，最终均依赖 Trial | 受阻仍更新标志，输出携带旧数据，错用同名 Channel，未交付就置位。把交付条件改成有效即记录应在第 3 拍沿后检出 |

各顶层以单个文件调用，不给 `--lib`，从另一工作目录验证相对路径。独立整数与事务模型对照沿前、沿后，至少两个参数点，覆盖满替换、极值、阻塞、复位取消和同拍清除。对照解释器、双 RTL 及两种直接网表。Yosys 通用综合前后分别用 Icarus 重放。核对命名空间、可达实例、特化和状态量，映射回读原文件、实例行与定义，不能把两个同名模块合并。负例必须报告私有访问或缺失导入。输入摘要或生成名变化与行为改变分开记录。

## 复测

当前 [AudioMeter](../../examples/imports/AudioMeter.xum) 和另两份示例通过相对路径显式导入 [Trial](../stdlib/trial.xum)。下面的历史回放从 1.0.0 固定修订提取对应的示例与原库，保留当时的相对路径、锁与来源摘要。复核时请保留 Git 历史。

[最小例与两类库的直接用法](../../docs/import-usage.md)只需 Rust 工具。以下回归从仓库根运行，需 Python 3.11+。短测运行解释器、两种工作目录、来源清单、四输出文件和映射核对、拒绝及移动恢复。完整硬件复测另需 Icarus 和 Yosys。可选 ORC 在 Linux x86-64 按 [LLVM 21 构建条件](../../docs/stage-7d3.md)准备。

```sh
cargo build --locked --release
python3 -m experiments.import_usage --compiler target/release/xumi --quick
python3 -m unittest discover -s experiments/import_usage -t .
python3 -m experiments.import_usage --compiler target/release/xumi --json target/import-usage.json
cargo build --locked --release --features llvm-orc --target-dir target/import-jit
python3 -m experiments.import_usage --compiler target/release/xumi \
  --orc target/import-jit/release/xumi --json target/import-usage-orc.json
```

预登记提交为 `3b45682`，两类工程和 Trial 声明为 `ba347b5`。另在 `db7820e` 增补最小组合例与迁移检查。Xumi 0.6.0、Icarus 12.0、Yosys 0.52。两份实际程序摘要及每个输入、变异和输出的摘要见[归档](results.json)。使用当前试用库，包含 `693c49d` 的 XNarrow 修订。旧式显式文件清单在导入可用前作过逻辑对照，不计入下面的导入结果。

| 入口 | 参数与正例 | 每条执行路径 | 综合前后状态位 |
| --- | --- | ---: | --- |
| Widen | 8 位补码扩到 16 位 | 4 个组合输入 | 0 |
| AlarmPanel | W 为 1、4、9 | 每组 264 拍 | 2、8、18 |
| AudioMeter | W/N 为 9/8、10/8、17/4 | 每组 268 拍 | 12、12、8 |

解释器、显式 ORC 和四种输出各自综合前后都通过 7 组正例，共 1,596 个上升沿及 4 个组合输入。6 组首拍复位前不查输出，其余 1,590 个沿前及全部沿后都核对。两个故障另计，AlarmPanel 在第 2 拍沿后 `power_pending` 应为 1、实为 0，AudioMeter 在第 3 拍沿后 `pending` 应为 0、实为 1。故障只计至首差。正例 56 次硬件回放、故障 16 次，均通过。

[独立模型](cases.py)按集合存留告警位，在实际交付时从原始有符号样本推导削波方向。[回归程序](replay.py)将库和示例复制到临时目录，编译时只传顶层。先各自解析两种 RTL，两种直接网表用 `read_rtlil` 读取并导出仿真文件。四路都运行 `synth -flatten -noabc`，在通用综合前后分别核对输出。分开检查库的输入清单和可达定义。映射检查回读模块、实例、信号与生成位置，核对四份文件和编译器验证结果。移动私有寄存器文件须拒绝旧映射并可恢复。通用触发器计数不能推算器件面积或时序。
