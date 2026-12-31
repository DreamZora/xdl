# 52T　目标模型与时序端点覆盖

> [53c 的隔离工具](stage-53db.md)和[53d 独立计算](stage-53dsp.md)补验了一拍 DSP 的 16 个捕获端点。下面的原始覆盖工具仍如实报告其自身缺失的路径。

映射能成功、仿真模型能展开、数字回放符合预期、布线后同域时序达标是四项独立判断。已有网表的逐事件数字验证见[第 60 阶段](stage-60.md)。本轮在[目标扩展](target-extensions.md)边界内增加[覆盖工具](../xumi_tools/coverage/__init__.py)。本地可信的 TOML 合同描述需要核实的范围，器件数据库、映射命令和编译器语言均未改变。

## 实测结果

[预登记](../experiments/stage52coverage/README.md) `e920993`，工具 `ccae13c`，复测与[归档](../experiments/stage52coverage/results.json) `9bafabe`。用 Yosys 0.52、Icarus 12.0 和 nextpnr 0.9-3，种子 41。两次完整重建连同故障检查的结果一致。

| 映射和合同 | 独立映射后数字回放 | 模型展开 | 同域数据脚 | 时钟目标 | 同域关键路径 | 裕量 |
| --- | --- | --- | --- | --- | --- | --- |
| [UP5K 逻辑乘法器](../experiments/stage52coverage/soft.toml) | 65,536 对通过 | 通过 | 48 / 48 | 50 MHz | 23.635 ns | −3.635 ns |
| [UP5K 硬乘法器](../experiments/stage52coverage/dsp.toml) | 65,536 对通过 | 通过 | 0 / 16 | 50 MHz | 未覆盖 | 无法判定 |
| [HX1K 片内 RAM](../experiments/stage52coverage/ram.toml) | 1,540 拍、3,079 个观察点通过 | 通过 | 16 / 16 | 25 MHz | 4.847 ns | +35.153 ns |
| [ECP5 片内 RAM](../experiments/stage52coverage/blackbox.toml) | 未运行 | 4 个 DP16KD 为黑盒 | 16 / 16 | 25 MHz | 8.792 ns | +31.208 ns |

两组乘法均由[51 的寄存器全积](../experiments/stage51timing/Product.xum)直出字级 RTLIL，综合时切换 `-dsp`。输出寄存器打包方式会改变每一位需要核查的输入数。硬乘法器的 16 个寄存器都在实际布线中，报告却缺少同域端点和频率，不能当作零延迟。两组 RAM 由同一份 [256×16 掩码写工程](../experiments/stage39b/Manual.xum)输出 SV，检查输出 `delayed` 的 16 个下游寄存器。ECP5 使用独立模块布线，黑盒没有行为可供验证。

## 合同如何使用

1. 由可信构建流程固定 `format = "xumi-coverage-v1"`、顶层名称、扁平映射网表的全部活动单元类型与准确数量。合同和构建摘要凭据都由调用方提供。凭据是四个原始文件的 SHA-256 字典，键为 `contract`、`netlist`、`routed`、`report`。在一次受控构建结束时写入并单独保管。摘要可发现交换和事后修改，无法证明凭据自身来源。不要对拿到的未知文件现场重算凭据再当作验证。
2. `model.sources` 选定入口，`model.defines` 传入无值宏，`model.files` 列出同目录下所有入口和包含文件的文件名与固定摘要。默认仅检查文件。显式传入 `--elaborate` 后才运行工具，将固定快照交给 Icarus 预处理与实际顶层展开，再让 Yosys 追踪可达参数特化单元和黑盒。仅支持列明的字面量包含文件。临时目录不提供安全隔离，只能对可信输入、工具和模型执行。通过展开无法排除模型行为错误，因而命令固定报告 `functional_replay = "not_run"`。上表的回放来自实验另跑的独立判据。
3. `timing.settings` 指定器件和封装等字段，`clock` 和 `edge` 指定实际布线事件，`frequency_hz` 同时核对布线目标和报告约束。按 `port` 与 `width` 从每个输出位出发，经 `through` 指定的单元和端口反向查找到 `capture` 指定的寄存器。要求时钟连线及参数匹配，再用所有已接的数据脚作为分母，逐脚核对同域事件及驱动连线。端点选择由可信合同负责，换封装、映射结构或原语时必须复审所列数据脚、时钟极性和相关参数。
4. 使用 nextpnr 的 `--write routed.json --report report.json --detailed-timing-report`。核对同域关键路径的连续性、布线连接、延迟和与最大频率的一致性。关键路径反映该时钟域报告中的最差路径。数据脚覆盖只检查合同指定的子集，不能外推到其它引脚、所有内部时序弧、保持、跨域、外部接口、器件角或实板签核。当前适配单一事件、标量内部引脚、非负分段延迟和整皮秒的报告。

## 从仓库根复测

离线运行 `python3 -m unittest xumi_tools.coverage.test_coverage && python3 -B -m experiments.evidence_audit experiments.stage52coverage.test_archive`。重建需 Python 3.11+ 和 [42 的器件环境](stage-42paths.md)。如果使用本仓库的本地工具布局，可在已加载 iCE40 和 ECP5 工具环境后运行以下命令。输出目录必须尚不存在。

```bash
python3 -m experiments.stage52coverage --compiler target/release/xumi \
  --out target/52t --compare
d=target/52t/ram
python3 -m xumi_tools.coverage experiments/stage52coverage/ram.toml \
  --netlist "$d/mapped.json" --routed "$d/routed.json" --report "$d/report.json" \
  --model-root "${XUMI_ICE_ROOT:-/usr}/share/yosys/ice40" \
  --receipt "$d/receipt.json" --elaborate
```

`--compare` 只允许编译器文件摘要变化。覆盖命令退出码 0 表示凭据匹配、模型可展开且所选时序检查通过，1 表示证据不足或检查未通过，2 表示输入无效或绑定不符。重建对每种结果分别断言，预期违例、黑盒和漏测均须保留。七项反例覆盖交换报告、模型缺失、摘要不符、缺凭据、未授权展开、删除单脚和将约束改成 12 MHz。删除后在 15 / 16 处报告具体缺失单元与引脚。
