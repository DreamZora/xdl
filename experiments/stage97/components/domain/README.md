# 97 存储与跨域组件验收

用当前 `xumi` 检查三种调用。显式原生工程、`728c782b` 的旧试用键和小写试用键分别在独立目录编译。新调用者通过 `--library-root experiments/stage97/components/lib` 指定根。按实际源文件、特化参数、端口及触发关系检查来源。使用同一套独立输入和预期，不从任一被测版本采样产生参考值。

| 调用者和输入 | 预期与反例 |
| --- | --- |
| [LineTap 和 RouteLookup](../../../stage46i/oracle.py) | 扁平逐位表。低高两段连续，越界均不选，单行段行号为 0。同址分别查 `masked_read_old` 的原值与 `masked_read_new` 的合并值。无读保持，同步复位清读结果、不改存储。互换策略、丢掩码、漏选高段第一行须按[既有首差](../../../stage46i/__main__.py)报错。 |
| [SensorHub 和 LampBank](../../../stage46e/oracle.py) | 两套交付序号和队列分别核对 `event_sync` 与 `async_queue`，一端阻塞时另一端仍按各自时钟运行。含双钟同时沿、停钟、共同复位取消待交付项及 `reset_ready` 第 2+N 沿后有效。提前启动、强行消费、翻转载荷须按[既有首差](../../../stage46e/__main__.py)报错。单侧复位、非二次幂深度须拒绝。 |
| [LevelBridge](../../../stage6b/cases.py) | `level_sync` 在目的下降沿采样源上升沿保存的值。仅稳定电平，停钟间脉冲可以丢失。单独复位源与目的，核对两级释放、同时沿采旧值。翻转源数据应在事件 6 首差，绕过同步器须拒绝。 |

正常与注错都核对解释器、双 RTL 和两级 RTLIL 综合前后。统一取 `synth -flatten -noabc` 的触发器、组合单元与最长组合级数，核对存储份数及跨域采样链，撤销后重放首差前缀。另对 16 位、256 行的两种掩码 RAM 做 HX1K 目标映射，分开记录实际块 RAM 推断、门级展开和原始数字模型的读写行为。工程回归不能当成封存工程或独立作答。此处不做时序签核。

## 从仓库根复测

需要包含 `728c782b` 与历史样例的完整 Git 历史、Python 3.12+、Icarus、Yosys 及其 ABC 和原始数字模型，另建带 LLVM 21 的 ORC 程序。编译与解释仿真本身用单个 `xumi`。结果见[第 97 阶段记录](../../../../docs/stage-97-components-domain.md)。

```sh
d=experiments/stage97/components
target/release/xumi "$d/domain/Forward.xum" --library-root "$d/lib" --emit rtlil -o target/forward.il
cargo build --release --locked --features llvm-orc --bin xumi --target-dir target/domain-orc
python3 -m experiments.stage97.components.domain --compiler target/release/xumi \
  --orc target/domain-orc/release/xumi \
  --model "${Xumi_ICE_ROOT:-/usr}/share/yosys/ice40/cells_sim.v" --json target/domain.json
cmp target/domain.json "$d/domain/results.json"
```

先按独立判据检查行为、网表和拒绝，再逐项比较归档。工具版本、诊断或面积变化时查看 JSON 差异。
