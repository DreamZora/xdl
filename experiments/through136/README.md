# 第 126～136 阶段：冻结对照与验收

开发基线 `d45a5c3b`。按[实施合同](../../docs/roadmap.md#第-125-至-136-阶段)和[独立性要求](../../docs/python-independence.md)交付。先登记保留任务和判据摘要，详细输入与故障点由独立会话隔离，冻结实现后再迁移。公开题、回归和同一答案重放不重复计为独立作答。

| 阶段 | 保留任务与独立判据 |
| --- | --- |
| 126 | 多端配对派送。按每端独立接受、停顿、交付、取消核对结构化载荷；同位宽换字段和同型换来源分开判断 |
| 127 | 预约与取消。核对沿前历史、复位、使能、前提丢失、未触发和到期首差；验证关闭后硬件不变 |
| 128 | 两版分拣机。重放错序、停顿与同拍替换，记录首个实际副作用，避免将插拍直接判错 |
| 129 | 跨层分发。按特化与实例核对声明和实际资源，不以图深度推断物理时序。预算越线、证据未覆盖和工具失败分开 |
| 130 | 矩形单元阵列修补。用逐项坐标预期核对更新、越界、重排与未知控制；复核原位序、可见引脚和额外逻辑 |
| 131 | 不同宽度的配置分区。多种记录共用一份配置，换单端类型、错表、错序、恢复时比较定义与实际实例 |
| 132 | 两个不同宽度的采集端与回放端。先按逻辑字节写入、读取、掩码、保持及冲突核对，再查物理复制、非对称访问和禁用路径 |
| 133 | 相同特化两实例只替换其中一个。按物理路径逐拍核对参数、引脚、复位和延迟；无模型的外部输入不能算作内置仿真成功 |
| 134 | 双时钟带编号交付。核对同时沿、停钟、重复、取消、未决项及形式反例，分开列出有界检查和完整证明 |
| 135 | 保留同一批带存储的工程输入，比较两版边界位置与物理时序。固定器件、引脚、目标和种子，单独列出缺弧、真实违例与超容量 |
| 136 | 跨层报文升级：将原数据扩为标签、错误、尾标，经过缓存、仲裁、流水、跨域、存储和输出。在 Xumi、Chisel、SpinalHDL 和 Veryl 上按独立事务队列及相同停顿、复位核对修改传播和硬件成本 |

每项新语义和正式组件按[四轮规则](../../docs/circuit-validation.md#四轮验证与收录条件)交付最小正反例、两种不同领域、保留迁移与独立修改。独立作答在不同会话，默认同模型设置、同等可见起点与文档、每份 15 分钟、首稿后至多两次公开诊断修正，隐藏输入不作调试用。记录首稿、首差、误改、修复、等待及不可观察的模型修订和 token。合成前后与实际器件成本分开；不从一份作答推断生产率。

每条原生工具路径必须能在没有 Python、仓库、全局包缓存和旧脚本生成的必需文件时工作。宿主测试驱动可提供输入、独立参考和检查输出。外部 EDA、Git 等只按显式请求提供；验收中记录实际工作命令和拒绝、修复及恢复，不将只跑帮助命令算通过。

## 一次修改，五类证据

[原版](encoder/before.xum)在寄存器之后转格雷码，[新版](encoder/after.xum)在写入寄存器时转换。先只用 `xumi` 比较结构和外部行为：

```sh
x=target/release/xumi
d=experiments/through136/encoder
"$x" diff "$d/before.xum" "$d/after.xum" --sim "$d/vectors.jsonl"
```

两版的 `delayed` 含义不同，输出延迟相同。21 拍里沿前可比 20 次，沿后 21 次，均一致。独立向量按 0～15 的格雷码表取值，包含中途复位。要同时查综合、等价和物理差异，按[物理复测](../stage135/README.md)准备 `tools.toml`，将其绝对路径赋给 `XUMI_PHYSICAL_TOOLS`。每次指定一个新输出目录：

```sh
work=$(mktemp -d)
yosys=$(command -v yosys)
"$x" diff "$d/before.xum" "$d/after.xum" --sim "$d/vectors.jsonl" \
    --synth sv --yosys "$yosys" --budget "$d/budget.toml" \
    --equiv --equiv-yosys "$yosys" \
    --timing "$d/ports.xumt" --target "$d/device.toml" \
    --toolchain "$XUMI_PHYSICAL_TOOLS" --physical-out "$work/routed" \
    --json > "$work/diff.json"
```

检查 `changed`、`behavior`、`synthesis`、`equivalence`、`physical`，不要只看退出码。移位量改为 2，触发器位数仍是 8，但第 4 拍沿后 `code` 应为 12、实为 10。恢复电路、只把预算收紧到 7，则行为相同，退出 2。[联合回放](compare.py)还检查设计中的 `verify`、故障包和重建后的位流。它从同一份逐拍预期取 `inputs` 运行设计内规则，不把预期值传给规则。

## 用解包的同一个程序复测

按[本机验收包](../stage136delivery/README.md)得到 `out`、`compiler` 和可选的静态 ORC 版本。从仓库根用 Bash 启动[分组检查](recheck.sh)，例如：

```bash
bash experiments/through136/recheck.sh "$compiler" behavior "$out/behavior"
bash experiments/through136/recheck.sh "$out/orc/kit/xumi" static "$out/static"
```

每组须用新目录。日志按用例分开保存，失败时返回非零并打印对应日志末尾。宿主需 Linux x86-64、Python 3.11+、bubblewrap、strace、jq、Icarus、vvp、Yosys 和 ABC。脚本里的 Python 对照、编译其他语言、生成物理输入和核验结果都在隔离环境外。以下各组使用默认解包程序，只有 `static` 使用静态 ORC。

| 组 | 内容与额外条件 |
| --- | --- |
| `stream` | [五个正式组件](../stage126/README.md)、跨域适配、同型接线和布局 |
| `sources` | [本地及回环 Git](../stage126vendor/README.md)、清单和锁、编辑器与撤销 |
| `data` | 记录、枚举、配置表、多类型参数、模板与寄存器表；[客户程序](../stage131regmap/README.md)另需 C、C++ 和 Rust 编译器 |
| `storage` | 数组更新、混宽与双钟 RAM、双口与仲裁；[器件回放](../stage132/physical/README.md)需 HX8K 数据、nextpnr 和 IceStorm |
| `behavior` | 设计内规则、首差、事务、离线故障包、`trace` 和 `assist` |
| `resources` | 值域、外部工具故障恢复、综合预算和层次归因 |
| `ip` | 扩展包、实体绑定、外部 RTL 接口和双实例替换 |
| `proofs` | 独立合同、跨时钟交付、形式求解与反例、激励和计分 |
| `physical` | 两种器件的映射与位流、上述五类证据、[记录器与重排](../stage136/README.md)。指定 `XUMI_PHYSICAL_TOOLS` 和 `XUMI_ICE_ROOT`，宿主需 `icebox_vlog` |
| `devices` | 映射、物理回放、STA 和[七个原生包](../stage135packages/README.md)。按该页指定 `XUMI_ICE_ROOT`、`EDA_ROOT`、`NEXTPNR`、`ICESTORM` 和 `XUMI_LIBERTY`，宿主另需 OpenSTA |
| `coverage` | 将[四组布线输入](../stage135timing/coverage/README.md)的绝对目录赋给 `XUMI_COVERAGE_INPUTS`。验证漏脚、负裕量、黑盒和完整模型 |
| `static` | 无系统库的模式下测目录、带类型组件、工程和恢复；外部验证另显式挂载 EDA |

六类电路、整机和计时另按[合并验收](../iteration/README.md#同一程序的合并验收)、[三类整机](../iteration/systems/README.md)和[四语言对照](../stage136/README.md)复测。独立测量窗口不要与大规模编译共用核心。
