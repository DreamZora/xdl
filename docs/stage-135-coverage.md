# 用 xumi coverage 检查模型和布线后时序

同一时钟域能报出频率，仍可能漏掉某个数据脚；布局布线成功，也可能只有黑盒模型。用 [RAM 合同](../experiments/stage52coverage/ram.toml)检查一组已知来源的 Yosys 映射网表和 nextpnr 布线产物：

```sh
d=target/coverage/ram
target/release/xumi coverage "$d/contract.toml" \
    --netlist "$d/mapped.json" --routed "$d/routed.json" --report "$d/report.json" \
    --receipt "$d/receipt.json" --model-root "${XUMI_ICE_ROOT:-/usr}/share/yosys/ice40" \
    --elaborate --iverilog "$(command -v iverilog)" --yosys "$(command -v yosys)"
```

输入、JSON 输出和退出码沿用 [`xumi-coverage-v1`](stage-52coverage.md#合同如何使用)。与旧命令相比，`--elaborate` 必须同时给出两个工具的文件路径。只对受信任的网表、模型和工具开启展开。此路径使用 Linux 进程监督和 procfs，每个子进程限时 60 秒。省略最后一行可只查模型摘要和时序，不启动外部工具。

- **核对输入。** 由可信构建流程记录合同、映射、布线和报告四个文件的 SHA-256，独立保管凭据。更换报告或修改文件后，原凭据会触发 `E_COVERAGE`。没给凭据时仍可诊断，但 `binding` 为 `unchecked`。
- **核对模型。** 合同逐项固定模型文件、入口、宏定义、顶层和单元数量。模型默认相对合同，或由 `--model-root` 指定。Icarus 预处理并展开实际顶层，Yosys 读取相同的预处理内容并跟踪参数特化后的可达模块。缺文件、摘要不符、仅校验文件、工具不可用、展开失败、可达黑盒和已展开各有独立状态。行为仍须另跑数字回放，`functional_replay` 固定为 `not_run`。
- **核对端点。** 用 nextpnr 的 `--write routed.json --report report.json --detailed-timing-report`。从布线后每个输出反查唯一驱动、合同指定的中间引脚、捕获寄存器、物理时钟和所有已接数据脚。按事件和驱动线路逐脚核销，列出缺失的 `cell`、`port`。再核对目标频率、同域关键路径连续性及分段之和是否与实测频率一致。裕量是周期减去同域最差建立路径延迟；该路径不一定属于选中的输出。保持、跨域、板外接口及器件角未签核。

退出码 **0** 只代表凭据、模型展开和所选时序检查同时通过；**1** 表示缺证据或检查未通过，仍有完整 JSON；**2** 表示输入、连线或绑定不一致，诊断写入 stderr。漏路径不填零时延。

## 布线实测

按[复测入口](../experiments/stage135timing/coverage/README.md)重建四组输入，在无 Python、无仓库的隔离环境中运行同一 Rust 命令。使用 Yosys 0.52、Icarus 12.0、nextpnr 0.9-3、种子 41。结果与[预先登记的四组对照](../experiments/stage52coverage/results.json)一致。

| 工程 | 模型 | 已测/所需数据脚 | 同域建立裕量 | 退出码 |
| --- | --- | ---: | ---: | ---: |
| HX1K 片内 RAM，25 MHz | 已展开 | 16/16 | +35.153 ns | 0 |
| UP5K 逻辑乘法器，50 MHz | 已展开 | 48/48 | −3.635 ns | 1 |
| UP5K 硬乘法器，50 MHz | 已展开 | 0/16 | 未覆盖 | 1 |
| ECP5 片内 RAM，25 MHz | DP16KD 黑盒 | 16/16 | +31.208 ns | 1 |

用原凭据交换报告时拒绝；去掉凭据检查一份删去单脚的 RAM 报告时，定位到该脚并显示 15/16。恢复原报告、凭据、模型和工具后返回 0。
