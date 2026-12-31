# 12e　静态展开与不等长分区

## 预登记

以 `f3d6050` 为工程基线。[第三轮](stage-round3.md)把长度 (4, 3) 交给等长银行组时失败，原有布局计划也依赖登记过的文件摘要。两者均保留原记录。本轮用可单独导入的 Python 工具生成普通 Xumi。题目已公开，只作回归。参考手写文件、独立模型和故障判据不随工具调整。

| 反馈 | 可验收行为 |
| --- | --- |
| F03、F08 | 明示原坐标、元素宽度和低位起点，查切片、反向次序、非二次幂、单元素、零长度和越界。追溯模板和成品行，拒绝过期映射。 |
| F09 | 构造[分组中断](../experiments/irq_scale/README.md)的上层与组内接线。检查同宽误接、各路标记、清除与同拍再触发。区分复用定义和实例状态。 |
| F11 | 完整生成[分配器](../experiments/round3/allocator/README.md)，保留两块 4 位标签存储的独立深度、各一读一写、同址读旧值、掩码、尾槽和发放策略。六个故障沿用原首差，保留普通观测漏检。 |
| F12 | 维度和静态下标拒绝信号、布尔和负数。硬件索引生成有代价的显式选择链，缺少越界分支时报错。参数传递、同值特化和 `where` 仍由 Xumi 检查。 |

用解释器对照独立预期。主案例各跑 SV、Verilog-2001、字级 RTLIL、直接门级的综合前后回放。记录实际路径和未覆盖项。相同源码只执行一次，不把模板与手写版计作两个独立输入。保持 Rust 核心、原语法与历史归档不变。

## 怎样使用

[`xumi_tools.topology`](../xumi_tools/topology/__init__.py) 只依赖 Python 3.10+ 标准库。它由工程脚本显式调用，编译器仍只读展开后的普通 Xumi。模板可按分区分别设置读、写和占用更新。该工具不推断存储仲裁、越界写许可或掩码策略。

```python
from xumi_tools.topology import Layout, RuntimeIndex, pack

layout = Layout((4, 3), width=8, offset=5)
tail = [layout.at("payload", 1, i) for i in layout.columns(1)]
# tail[0] = slice(payload, 44, 37)
packed = pack(tail)
index = RuntimeIndex("slot", 2)
can_write = index.valid(len(tail))               # (slot < 3)
read_byte = index.select(tail, default="0")      # 第四种编码回零
```

- `repeat(n)` 和 `Layout` 只接受正整数长度。下标从零开始，`first="msb"` 反转元素顺序，保留元素内部位序。`pack` 的第一项位于低端。维度与静态下标拒绝布尔、字符串和硬件索引。具体工程还需限定可接受的规模。
- 运行期索引接受一个简单信号名和调用者声明的无符号位宽，生成显式比较和选择链。未覆盖的编码必须指定回退值。读取回退不阻止写入，工程应在授权路径上使用合法性条件。工具不解析信号声明，调用者仍须核对实际位宽和端点身份。
- 在项目内的 Python 模板文件中调用 [`Source.emit(text, role, *coordinate)`](../xumi_tools/topology/source.py)，同一角色与坐标只能写一次。`Source.write(path)` 生成 Xumi 与同名 `.xum.json`。按行反查时核对成品和对应模板文件摘要。侧表以项目根为基准，记录角色、零基坐标、一基模板行和生成行范围。它只证明生成来源，无法从连线自动恢复设计意图。

从仓库根生成可编译的两份工程并反查一条占用更新和一个中断入口。目录应为空。独立使用时在 `write` 和 `origin` 传入同一个 `root`，CLI 可用 `--root`。

```sh
work=$(mktemp -d)
python3 -m experiments.stage12e.generate "$work" --groups 3
python3 -m xumi_tools.topology "$work/Allocator.xum" 32
python3 -m xumi_tools.topology "$work/IrqBank.xum" 97
target/release/xumi "$work/IrqTree.xum" --lib "$work/IrqBank.xum" --lib "$work/IrqCell.xum" --emit netmap > "$work/irq.json"
```

## 迁移和故障结果

[生成器](../experiments/stage12e/generate.py)直接构造完整分配器、组和树。未读取旧源码推导连接。逐字节复核 44 行手写分配器、原中断组和 1～32 组全部树顶层。中断叶沿用原件。分配器模板函数为 57 行，未缩短手写量。新收益是共用维度、次序、回退和坐标检查。静态工具保留为可选项，泛型继续用已有参数和 `where`。

[完整记录](../experiments/stage12e/results.json)来自 `197922a` 的默认 release、Python 3.14.4、Icarus 12 和 Yosys 0.52。`f3d6050` 基线二进制的完整复测仅可执行文件摘要不同。四种输出分别经独立解析和 `synth -flatten -noabc` 前后逐拍核对，17 份正常与故障设计共 136 次硬件重放。下表拍数按每份正常轨迹计，故障另核对沿后首差。

| 用例 | 正常拍数 | 已验证的故障和代价 |
| --- | ---: | --- |
| [分配器](../experiments/stage12e/allocator.py) | 2,062 | 第 3 拍区分阻断重发、同址读新值、跨来源标签和漏写一位，第 4 拍区分错误释放，第 5 拍区分尾槽误授。逐位命中 6/6，普通输出漏掉少写一位，跨来源标签晚至第 6 拍。 |
| [分组中断](../experiments/stage12e/interrupts.py) | 59、149 | 1、3 组分别核对 32、96 路身份，33、99 个子实例，64、192 位状态。三组下交换第 1、2 组，第 2 拍 `pending` 由 `0x80000000` 变零。交换第 27、28 路，第 10 拍由 `0xaaaaaaaa` 变为 `0xb2aaaaaa`。 |
| [2×3 列选择](../experiments/round1/indices/probe.py) | 每种 121 | 用新工具生成相同表达式，沿用原单热点激励。反序和非法编码别名在第 2、5 拍暴露。固定取列与运行期选择均保留 10 位寄存器，四路综合后分别为 0、35 个组合单元。 |
| [原三级链回归](../experiments/round1/generate/README.md) | 9 | `W` 与 `W + 0` 共用一份特化，三级分别保存数据。中级旁路在第 4 拍由 1 变 2。硬件信号冒充参数、违反上界和就绪环分别报 `E_CONST`、`E_CONSTRAINT` 和 `E_COMB_LOOP`。该项未迁移。 |

**来源与硬件对照。** 分配器第 32 行对应 `held[1,2]`。第 12、13 行的两个 RAM 在双 RTL 和字级输出中分别保留 4×4 与 3×4、各一读一写。追加读口被 `E_RAM` 拒绝。直接门级检查 28 个独立标签触发器，各路综合后均为 47 位状态。三组中断的两个错接均在第 30 行输出驱动处报错。对照故障注入位置，组 1 和组内第 27 路分别由 `IrqTree.xum` 第 24 行和 `IrqBank.xum` 第 97 行生成。报告中的 `original_pin` 保留正常版本的四路引脚位置。这些来源由已知故障和独立模型核对，不能仅凭驱动行确定错误接线。

**规模切换。** 另在常驻会话中按 30 → 31 → 32 → 31 → 30 组执行原完整标记和认领序列，共 7,199 拍。切换只重建顶层。每步与干净进程逐项比较四种输出、映射和解释器轨迹，切回恢复原结果。该序列未再跑硬件仿真。未测 ORC、器件端口、时序、人工修改与配对速度。

## 复测

离线测试查静态边界、映射过期、原始工程和归档。短测另需默认 release。完整复测使用 Linux、Icarus、vvp 和 Yosys。`--check` 保留工具版本、故障、来源、资源和输出摘要，只放开两处编译器摘要。更换工具时可去掉该选项查看新报告。

```sh
python3 -m unittest discover -s experiments/stage12e -t .
cargo build --locked --release
python3 -m experiments.stage12e --quick
python3 -m experiments.stage12e --check --json target/12e.json
```
