# 82t3　配置表从标准单元布线到寄生反标

[配置表两稿](stage-82patch.md)从 [82t2](stage-82t2.md) 相同的映射网表出发，实际生成了布局、时钟树和详细布线。提取后，10 ns 工程预算下三个单元角的建立和保持检查均有正裕量。两稿最小保持裕量分别为 **0.134913 和 0.134065 ns**。第一次试布时原版确实有 81 个端点保持时间不足。

**范围限于这个标准单元模块的公开模型。** 无焊盘和封装，未作硅后实测。详细布线器在其支持的规则上末次违例数为零，但两稿都报告十次 `DRT-0349`，跳过了缺少 CUTCLASS 的 `LEF58_ENCLOSURE` 包围规则。涉及 Cont、Via1～4 和 TopVia1～2。未做独立 GDS 规则检查、LVS、天线、压降与串扰签核。只有一套互连提取规则，不能由三份单元库推断出三个互连角。

## 工艺与工具

- 采用 [OpenROAD 官方预编译包](https://github.com/The-OpenROAD-Project/OpenROAD/releases/tag/26Q4-4932-g463a21e510)。[项目的发行说明](https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts/blob/master/docs/user/BuildWithPrebuilt.md)列出了 Linux x86-64 预编译路径。本次将核过 SHA-256 的 deb 解包到私有目录。
- 使用 [IHP 公开 PDK](https://github.com/IHP-GmbH/IHP-Open-PDK) 对应的 [ORFS SG13G2 平台快照](https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts/tree/2a86cf5bcbc6a0161dcda6ec0f0cb5d55ad8714c/flow/platforms/ihp-sg13g2)。取工艺与标准单元 LEF、轨道、电源网格、线网估计和提取规则。三份 Liberty 分别为 fast 1.32 V −40 °C、typ 1.20 V 25 °C 和 slow 1.08 V 125 °C，与 82t2 逐文件摘要相同。[输入清单](../experiments/stage82t3/inputs.sha256)同时锁住可执行文件、Tcl 与模型。
- XDL `f80900b2` 导出的 Verilog 及 Yosys 展平、典型角映射结果来自 82t2。加入固定电平驱动前逐字节核对映射摘要。Yosys `hilomap` 把常量换成库内 tie 单元。260 × 260 µm 模块内布置电源环和电源条，信号和时钟全局布线用 Metal2～5。
- [布线 Tcl](../experiments/stage82t3/route.tcl)中的位置估计只参与修复。详细布线后按 [OpenRCX](https://openroad.readthedocs.io/en/latest/main/openroad/rcx/README.html) 使用 `IHP_rcx_patterns.rules` 的模型 0 提取。每个角在[独立进程](../experiments/stage82t3/sta.tcl)重新加载布线后网表、该角 Liberty、SDC 和同一份 SPEF。沿用 82t2 的输入最小/最大 0.10/0.20 ns，输出 −0.05/0.15 ns，输入转换 0.05 ns，输出负载 0.01 pF。时钟实际传播，复位屏蔽仍作为数据检查。

## 先处理保持时间，再查负载

[前两次试布记录](../experiments/stage82t3/diagnostics.json)保留了最差路径和电气检查。第一次原版仅布局、时钟树和布线，典型角最差建立裕量 7.924994 ns，最差保持裕量 −0.134230 ns。第二次在时钟树前修复高扇出等负载，在时钟树后以 0.18 ns 余量修复保持，典型角保持均转正。新增保持缓冲和根时钟缓冲仍有 4 / 2 个超扇出引脚，另外 7 / 6 个时钟树占位负载的悬空输出无寄生。两次均不计为完整通过。

最终两稿使用同样的 50 µm 缓冲间距与 30 µm 分支点参数，构造分级时钟树，关闭占位负载，在保持修复后再做一次驱动及扇出修复并重新合法化。每次改变连接均重新详细布线与提取。没有删除时序路径或改动预算。最终各角的最大扇出、负载和转换时间检查无违例报告。

| 详细布线及反标 | 原版 | 修改版 |
| --- | ---: | ---: |
| 单元面积（µm²） | 10,952 | 11,404 |
| 线长（µm） | 18,446 | 20,356 |
| 过孔数 | 3,281 | 3,619 |
| 时钟树寄存器终点 | 89 | 90 |
| SPEF 网络 / DEF 普通网络 | 617 / 617 | 641 / 641 |
| 未反标 / 部分反标驱动 | 0 / 0 | 0 / 0 |
| 每个单元角每种检查的端点 | 108 | 110 |

逐网匹配 DEF 与 SPEF 的网络名、端口和实例引脚，分别检查电容、电阻段和 OpenSTA 的驱动反标报告。电源与地在 DEF 的 SPECIALNETS 段，未计入表中。每稿按每个 D 引脚与输出引脚各取一条最差路径，起终点必须属于 82t2 的结构可达集合。对寄存器另查实际时钟树的起始端、末端 CLK 和传播时间。原版 89 个 D 加 19 个输出，修改版 90 个 D 加 20 个输出。这里的覆盖指每个端点，不等同 82t2 的逐起终点对检查。

| 10 ns 传播时钟 | 原版 min / max 裕量（ns） | 修改版 min / max 裕量（ns） |
| --- | ---: | ---: |
| fast | 0.134913 / 8.562853 | 0.134065 / 8.605525 |
| typ | 0.178588 / 7.940540 | 0.171910 / 7.967875 |
| slow | 0.224925 / 6.839963 | 0.214899 / 6.879434 |

- 完全省去 SPEF 后，未反标驱动正好变为 617 和 641 个。典型角最差 max 表面上增加至 8.176784 和 8.360583 ns。只删时钟网络的 SPEF 段，工具两次都报告恰好一个未反标驱动 `clk`。两组均不能判为覆盖完整。
- 典型角收紧至 1 ns 后，最差 max 各降 9 ns 至 −1.059460 和 −1.032125 ns，分别有 84 和 97 个端点违例，最差 min 不变。
- 布线后的 Verilog 在 Icarus 用同一典型角库生成的功能模型重放原版、修改版和修改版关闭旁路三组。每组 701 拍、2,103 次观察，输出与 82 的独立预期一致。功能仿真没有注入 SDF 延迟。

## 从仓库根复测

[摘要](../experiments/stage82t3/results.json)与[压缩原始证据](../experiments/stage82t3/evidence.json.gz)包括每稿的 DEF、网表、SDC、SPEF、每个端点的路径报告、反例及外部行为。归档去掉 SPEF 日期和工具日志内平台路径，避免本机目录影响比较。离线检查无需 EDA 软件。

```sh
python3 -m unittest discover -s experiments/stage82t3 -t .
python3 -m experiments.stage82t3 --check
```

重新布线需 Linux x86-64、Python 3.11+、Yosys 0.52 与 ABC、Icarus、默认 Xumi 编译器。联网准备工具与 PDK 时使用 curl、dpkg-deb 和 sha256sum，只从上述两个固定来源下载，验证后才运行。选择不存在的目标目录。已准备好时可直接指定已有的 `--bundle` 目录。

```sh
work=$(mktemp -d)
sh experiments/stage82t3/prepare.sh "$work/bundle"
python3 -m experiments.stage82t3 --compiler target/release/xumi \
  --bundle "$work/bundle" --out "$work/run" --compare
```

`--compare` 核对布线、反标、故障和行为摘要，允许新编译器摘要不同。新输出中的 `results.json` 单列实际编译器。变更布局或模型时重新测量，保留原有结果。
