# 9a · 以工程清单选择器件、原语与工具

下文记录原版适配器。在 `612db20c` 修订复现原始清单；当前示例用[原生工程及两档延迟](../examples/targets/README.md)。

## 预登记

以[扩展第 3 步](architecture.md#时序与器件扩展路线)和[虚构双目标实验](target-extensions.md#扩展的准入实验)为准。先验证输入隔离、版本和失效，再用有独立期望的真实外部调用判别缓存。只动包、工程清单及实验工具，核心零改动。

1. 保持无目标工程兼容。已有 `xumi.toml` 通过可选 `[target]` 显式指定 `device`、`primitive`、`toolchain` 三份相对路径。各包冻结角色、名称、版本、内容摘要、依赖和附带文件。调换声明顺序、搬移目录、插入未声明文件不能改变选择。错角色、格式或版本、重名、环、缺件、工具不匹配均拒绝，错误后可恢复。读取声明不运行工具。
2. 两个串联缓冲器，共用一个 Xumi 行为模型，首级和末级都接输出，逐个核对实例、端口和源位置。Rust 解释器重放 0、1，两个输出均等于输入。映射后用 OpenSTA 2.0.17 重放[五个场景](../experiments/sta_probe/README.md)。速度 A/B 仅模型不同，每级 2/1 ns，虚拟周期 5 ns，输入输出各扣 1 ns。慢路最大裕量依次 −1/+1/−1 ns，7 ns 下均通过。每次都应有两端点各最小、最大共四项，漏写、错拼、误切必须检出恰好缺慢路两项，即使进程退出 0、最差裕量为正。
3. A→B→A 每步与空缓存干净运行对比，包括版本、映射、实际报告及覆盖。分别改包版本、速度级、间接依赖、模型文件、工具配置、Xumi 源及测试，按真正被消费的输入复用或重建。变更时拒用过期结果，记录实际调用和命中。固定可复测命令、数据、故障和未覆盖范围。
4. 该实验只承诺声明式包加载、选定模型、两级单元映射及夹具验证。无实际器件频率、板级验证或任意网表综合结论。候选原语行为、通用时序导出及真实器件布线由后续节点验证。

## 实测与复现

**9a 在上述边界内通过。** 工程入口见 [xdl.toml](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/targets/xdl.toml)，包格式与 Python API 见[清单实验](../experiments/project_manifest/README.md#可选目标包)。实测使用 Python 3.14.4、Rust release `xdl 0.6.0` 和 OpenSTA 2.0.17。Python 入口需 3.11 以上，`sta` 可经 PATH 或 `--sta` 指定。仅对可信工程显式运行此适配器，运行时会执行工具包引用的 Tcl。

```sh
cargo build --locked --release
python3 -m experiments.project_manifest examples/targets/xumi.toml --inputs
python3 -m experiments.project_manifest examples/targets/xumi.toml --compiler target/release/xumi
python3 -m unittest discover -s experiments/project_manifest -t .
python3 -m unittest discover -s experiments/stage9a -t .
python3 -m experiments.stage9a --compiler target/release/xumi --json target/stage9a.json
python3 -m experiments.stage9a --compiler target/release/xumi --check experiments/stage9a/results.json
```

[归档](../experiments/stage9a/results.json)保留 A 的完整输入锁、工具版本与二进制 SHA-256、映射记录、三档延迟下五种场景的实际输出摘要、每步完整证据摘要及耗时。最后一行要求原工具字节一致，只忽略本次计时。不同构建请先运行上一行，仍会完整比较每步独立预期和冷热结果。清单 11 项、报告 2 项单测均通过。

### 包如何影响结果

- Device 从 `slow.toml` 切到 `fast.toml`，经 `family → views` 选择与速度级匹配的 Liberty。直接改速度级，或只改间接依赖的模型指向，均能复现 −1 到 +1 ns 的转变。只把 A 文件的单元延迟改为 1.75 ns，慢路变为 −0.5 ns。
- Primitive 带入 `Buffer.xum` 供解释器重放两种输入。适配器从真实 IR 读取直接引用，和 Rust 输出的实例、引脚、位、来源映射核对。包将 `data/y` 对应到 `BUF.A/Y`。生成网表再与[手写对照](../experiments/sta_probe/demo.v)逐字核对，只统一虚构单元名。`demo.a` 与 `demo.b` 回指 [demo.xdl](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/targets/demo.xdl) 第 2、3 行第 10 列。前插空行后两处行号都加一。故意让第二级也直接接 x 时，两个测试输入仍正确，结构检查检出错接。
- Toolchain 明确选用版本固定的适配器、超时和[脚本](../experiments/sta_probe/demo.tcl)。逐端点核对覆盖和裕量，另查进程、警告数和报告指纹。五个场景的最大检查实测如下。每个完整场景还核对快、慢两条最小检查，A 为 +2/+4 ns，B 为 +1/+2 ns。

| 场景 | A 快 / 慢 ns | B 快 / 慢 ns | 命中端口 | 缺项 |
| --- | --- | --- | --- | --- |
| 7 ns | +3 / +1 | +4 / +3 | 2 | 无 |
| 5 ns | +1 / −1 | +2 / +1 | 2 | 无 |
| 漏约束 | +1 / 无 | +2 / 无 | 1 | slow.min、slow.max |
| 错拼端口 | +1 / 无 | +2 / 无 | 1 | slow.min、slow.max |
| 误切路径 | +1 / 无 | +2 / 无 | 2 | slow.min、slow.max |

漏检三例一律标为 `incomplete`，误切时警告数为零。五个故障分别改错工具版本、速度级、传递依赖版本、单元引脚与实际接线，逐例检查失败原因。修复后均命中原 A，且没有错误结果污染原构建。

### 分段复用与限制

[检查入口](../experiments/stage9a/__main__.py)在临时工程中执行 12 步。第一轮切换 A→B→A，后续各单因素编辑从 A 出发，最后还原。每步都另建空缓存，比较全部输入、IR、映射、行为、外部报告及覆盖的摘要。全部相等。

| 变更 | 实际重新执行的步骤 |
| --- | --- |
| 首次构建、移动 Xumi 源行、移动行为库源行 | IR 与映射、仿真、目标绑定、STA |
| 修改原语包版本 | 目标绑定、STA |
| 更换目标、速度级、间接模型引用、Liberty 内容或工具超时 | STA |
| 修改测试输入文件 | 仿真 |
| 恢复 A 或最终还原 | 无 |

测量按[适配器](../experiments/stage9a/adapter.py)阶段分开，增量执行了 3 次前端、4 次仿真、4 次绑定、9 轮外部 STA。对照每项都执行 12 次。每轮 STA 含准备临时文件、五个进程和解析，增量共 570.30 ms，干净共 748.18 ms。不计工具身份查询、清单复制和额外故障注入。一次执行只能确认调用范围，不能量化长期性能收益。

缓存限单进程、同一适配器实现。以整包依赖为粒度，连已声明的备用视图也计入摘要，可能多失效。只检查声明的文件和两个可执行文件，动态依赖与外部环境未完全锁定。绑定器仅接受本夹具的单比特直接连线，采用现成虚拟钟脚本，未实现任意原语选择、通用 SDC 导出、寄生参数或物理实现。单源路径的覆盖策略不能证明多源设计完整。
