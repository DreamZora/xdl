# 54d　独立 PLL 包与派生时钟

[lab.pll 1.0.0](../extensions/lab/pll/package.toml) 自带[原语描述](../extensions/lab/pll/primitive.toml)、[数字模型](../extensions/lab/pll/LabPll.sv)和[适配器](../extensions/lab/pll/adapter.py)。模型与 [9b](stage-9b.md) 字节相同。适配器只依赖 Python 标准库、调用方选择的 Xumi 编译器以及外部 Icarus、VVP 和 OpenSTA。它不读取实验目录，也不需要注册到编译器或通用工具中。

## 外部工程调用

在仓库根运行。需 Python 3.11+、已构建的默认 Xumi、Icarus 和 OpenSTA，实测 Icarus 12.0、OpenSTA 2.0.17。只运行可信包和可信工程。要保留证据，给 `--out` 一个新目录。省略该选项时仍向标准输出写完整 JSON。

```bash
python3 -m xumi_tools extensions --extension extensions/lab/pll \
  --run lab.pll:verify -- examples/stage54pll/project.toml \
  --compiler target/release/xumi --out target/pll-check
```

- [工程配置](../examples/stage54pll/project.toml)明确选择器件、主钟来源、接收模块及各自的时钟端口和其它输入。`file` 和 `libs` 相对工程配置，编译器、输出和包路径相对调用目录。原语引脚及倍率上限由包提供。频率预算、倍率、PLL 实例名、停钟刺激、输出观察点和独立样本由工程提供。
- 当前适配单一零相位整数倍关系和 50% 占空比。倍率为 1～8，频率为正整数 Hz。周期需能精确换算为整数 ps，半周期应能由 OpenSTA 的两位小数 ns 报告精确表示。两侧都要有一个已约束时钟。接收器时钟作为要求核对，不再建第二个主钟。拒绝重复派生与多个时钟所有者。
- 用两个真实 Xumi 模块输出的签名、L0 报告和 Verilog 建立连接。这个测试接口支持单比特端口，非时钟输入逐一绑定为 0、1 或同步测试复位 `"reset"`。输出探针必须属于指定接收时钟的上升沿域。每段 `reference_edges` 个参考上升沿，间隔 `gap_cycles` 个完整参考周期。每段第 3 个参考上升沿锁定，最后一次有效参考沿仍发出完整输出序列，超过下一期 1 ps 未到即失锁。首个输出上升沿采样复位，2 ps 后测试台释放复位，失锁后重新断言。逐个核对每个输出上升沿后 1 ps 的 `samples` 值。
- 仿真视图与 OpenSTA 引脚视图共用同一连接生成器。OpenSTA 读回主钟和派生钟的周期、波形、源端口、倍率和目标引脚，再逐一查询参考端模块、PLL 输入、PLL 输出、接收时钟四个引脚的实际网络。引脚库无路径弧，`path_analysis`、综合和物理实现均记为 `not_run`。数字锁定与停钟规则是实验模型的约定，不提供抖动、VCO、真实锁定过程或芯片频率保证。

## 验收与故障

在含空格的新目录中仅复制统一入口、扩展加载器、一个编译器、PLL 包及声明的工程文件，先写扩展锁，再带锁调用同一个入口。两次完整重放归档相同。

| 调用方 | 主钟与派生钟 | 输出上升沿 / 下降沿 / 接收样本 | 锁定与失锁时刻，单位 ps |
| --- | --- | --- | --- |
| [原 9b 工程](../examples/stage54pll/project.toml) | clk，50 MHz × 4 → 200 MHz | 28 / 28 / 28 | 50000、130001、230000、290001 |
| [另一份两级延迟工程](../examples/stage54pll/double.toml) | reference，40 MHz × 2 → 80 MHz | 14 / 14 / 14 | 62500、112501、287500、412501 |

第一份与历史记录核对原模型摘要、来源位置、主从关系、每条事件、生成的 SDC 和原有 OpenSTA 回读字段。第二份在 `multiply_clock/FAST` 派生 12.5 ns 时钟，`sink/pulse` 实际连至该输出，采样 `valid` 两拍后置位。两组工程均不依赖包内预设的业务行为。

[归档](../experiments/stage54pll/results.json)保留 23 个反例。第 2 个上升沿迟 1 ps、停钟中额外边沿和未失锁，分别报告 RISE 2、RISE 17、LOCK 2。另有四次 OpenSTA 正常退出却应拒绝的实测，分别为误指锁定引脚、接收端错接参考网络、倍率错误和额外派生钟。恢复模型后用原锁重跑与首次结果相同。

```bash
python3 -m unittest experiments.stage9b.test_clocks && python3 -B -m experiments.evidence_audit experiments.stage54pll.test_archive
python3 -m experiments.stage54pll --compiler target/release/xumi --compare
```

`--compare` 只允许编译器文件摘要变化。[预登记](../experiments/stage54pll/README.md) `2bd2ffa`，包和两项目 `54b65790`，隔离回放、时钟域与反例 `be9532a3`。
