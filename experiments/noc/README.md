# 三入三出、不同跳数的片上路由网络

[当前示例](../../examples/noc/README.md)用记录描述包，用方向接口和标准库传输。原生短测直接运行 `xumi project examples/noc/xumi.toml --matrix`。从仓库根对当前示例重放完整 296 拍，用下列命令；不设置 `XUMI_ORC` 时只测解释器。

```sh
XUMI=target/release/xumi XUMI_ORC=target/static-orc/x86_64-unknown-linux-gnu/release/xumi \
  python3 -m unittest experiments.noc.test_noc
```

默认 8 位标签另按实际引脚逐笔核账；65 位标签把最低位复制到第 64 位，检查跨字传递与包头选路。两组短测均取独立参考的前七拍。

## 原始工程与归档

以下历史复测固定读取 `612db20c` 的源文件和原故障位置，需本地 Git 历史。按[验收预登记](PLAN.md) `8ab7a1d` 实现[小型 NoC](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/noc/Fabric.xdl)。**九条来源到目的地的路径都有交付。** 296 拍接受 229 包，交付 223 包，满载复位取消 6 包。五个单点故障在解释器、ORC 和四种硬件格式综合前后均按预期首次出错。详细结果见[归档](results.json)。

## 范围与路径

```text
A ─┐
   ├─ pair ─┐
B ─┘        │
            ├─ core ─┬─ zero ─────────── 0
C ──────────┘        │
                     └─ transit ─┬─ one ─ 1
                                 └─ two ─ 2
```

- [两处合并器](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/noc/Merge.xdl)各有独立轮询状态与一包容量。两路同时有效时先选左侧，每次成功接收后优先另一侧。A 和 B 先合并，再和 C 竞争。两次局部轮询不保证每个来源获得同等总带宽。
- [中转和三个出口](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/noc/Slot.xdl)各有一个位置。数据前向逐级寄存，允许同拍取走和替换，反向空位信息可以组合传播。空闲网络中，C 到 0 经两级，A 或 B 到 1、2 经四级。已在队首等待的包可能阻塞本来可走另一方向的后续包。
- 包为单个 12 位字，目的地、来源、序号分别占 2、2、8 位。同来源与目的地之间按序，允许不同目的地交错。输入协议只允许来源和目的地编号 0～2，来源与输入端对应。保留码 3 不在合同内，没有错误码处理，不能接收未校验的任意头部。
- 生产者保持到上升沿前 `taken` 为 1。接收者只在沿前 `present & ready` 为 1 时取走。复位拍取消所有握手，同步清空六个位置与两个轮询状态。沿前引脚仍可能显示旧数据。第 24 拍三个出口均显示有效、就绪也全高，但正处于复位，不能记为交付。沿后全部清零。

## 归档复测

在仓库根使用 Python 3.10+ 标准库。短测运行实际解释器及编译拒绝检查。完整验证还需要 Icarus Verilog 12、vvp、Yosys 0.52。可在 Linux x86-64 上加 LLVM 21 版本交叉核对 ORC。

```sh
cargo build --release --locked
python3 -m experiments.noc --quick --compare
python3 -m experiments.noc --json target/noc.json
LLVM_CONFIG=llvm-config-21 cargo build --release --locked --features llvm-orc --target-dir target/noc-orc
python3 -m experiments.noc --orc target/noc-orc/release/xumi
```

省略 `--orc` 不计 ORC 验证，短测不计硬件回放。`--compare` 忽略可执行文件摘要，但会核对运行项目的全部归档字段，包括生成文本的字节数与摘要。当前编译器生成的六份 SV 与归档文本不同；严格比对请用归档程序：

```sh
python3 -m experiments.noc --compiler target/certify/build/release/xumi \
  --orc target/allocator-orc/release/xumi --compare
```

## 判据与证据

[参考](oracle.py)先按出口可接收情况释放位置，再由下游向上游搬移完整包。每条边单拍只能越过一级。前七拍固定三个不对称标签和一次受阻。第 6 拍三个出口同时交付。随后全阻塞 16 拍、复位再启动，三源分别给出 80、66、73 包，先停 16 拍再间歇就绪，最终全开排空。总计 296 次沿后及 295 次沿前观察。261 个受阻计数按“出口 × 拍”累加，同拍可能计多次。

另一个[交易账本](oracle.py)只看端口，直接读取解释器实际引脚结果。按九种来源与目的地组合分别排队，拒绝新包冒充已接收包、重复接收、受阻期间改变数据、越序与排空缺项。复位清账并单列取消数量。账本与逐拍模型的交付数完全一致。

| 交付数 | 目的地 0 | 目的地 1 | 目的地 2 |
| --- | ---: | ---: | ---: |
| A | 28 | 27 | 27 |
| B | 24 | 22 | 21 |
| C | 24 | 25 | 25 |

[实测入口](./__main__.py)对每个故障在临时目录只改一处真实 Xumi。六份源码变体共 48 次硬件回放，均使用同一条独立轨迹。原版全程比较，故障按首次差异判定。两种 RTL 分别以 SystemVerilog 和 Verilog-2001 模式单独解析，两种 IL 经 Yosys 读回并导出可仿真的 Verilog。综合均用 `synth -flatten -noabc`，检查层次、接口和组合环。原版三个文件共 73 行、6 个子实例、14 组寄存器。两个合并器各 14 位，四个单槽各 13 位，共 80 位。

| 故障及注入位置 | 首差，均在沿后 | 综合后单元数 / 触发器 |
| --- | --- | ---: |
| 原版 | 全程一致 | 232 / 80 |
| [固定优先左侧](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/noc/Merge.xdl#L19) | 第 2 拍 taken 从 010 变 001 | 220 / 78 |
| [互换两个邻居](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/noc/Fabric.xdl#L20) | 第 4 拍 present 从 100 变 010 | 232 / 80 |
| [尾端不入槽](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/noc/Fabric.xdl#L25) | 第 4 拍 present 从 100 变 000 | 203 / 67 |
| [出口 2 读出口 1 的状态](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/noc/Fabric.xdl#L30) | 第 4 拍 item2 从 0xa33 变 0 | 207 / 68 |
| [出口 2 接到邻居的就绪位](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/noc/Fabric.xdl#L26) | 第 5 拍 present 从 111 变 011 | 232 / 80 |

四种格式的上述计数一致。单元总数按综合后模块的 cells 条目统计，未做器件映射或时序分析。状态别名故障模拟读取另一实例的缓存，会使本来独立的 12 位数据在优化时被消除。没有据此断言编译器主动合并了实例。

## 对 Xumi 的反馈

1. **F01、F03，端点身份与实例状态。** 同宽反压位接错、互换邻居均能编译，综合面积计数也完全不变。建议优先试逐位连接检查和声明来源回溯，核对包、有效、反向许可是否属于同一路径。选择路由和仲裁优先级仍由工程定义。
2. **F05、F10，采样相位与稳定性。** 第 2 拍沿前接受 A、C，沿后用本拍相同输入重算时显示 B。若把沿后组合值记成交付，账本立即错位。协议检查应明确区分采样相位、受阻保持与复位取消。这些要求可放在通用验证工具。
3. **控制信号诊断。** 首稿用 `!rst & (!full | ready)` 试图压住握手，在 [Merge 第 13 行](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/noc/Merge.xdl#L13)第 22 列触发 `E_RESET`。保留专用复位角色，将同步复位时交易是否生效写入协议判据。建议诊断补充该输入在哪个域绑定为复位，并提示检查同步清空与组合屏蔽的差别。
4. **组合依赖和可读性。** 把 `pair.ready` 回连 `pair.take_left` 时，[Fabric 第 12 行](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/noc/Fabric.xdl#L12)准确报告 `E_COMB_LOOP`，给出了跨模块引脚到局部 `space` 的完整路径。上述两种拒绝在 IR 和四种输出各重放一次，未计入行为故障。合法前向引用保持清晰，普通 `local` 绑定在两种 RTL 中均被转义并标明 Xumi 源位置。

本次只验证固定的三入三出小网络。未做任意规模拓扑生成、虚通道、多拍包、跨时钟、无死锁证明、压力性能或面积时序外推。
