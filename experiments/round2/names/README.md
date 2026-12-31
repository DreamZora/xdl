# D · F17 保留字、上下文与改名建议

按[第二轮预登记](../../../docs/round2-protocol.md)试验三种处理方式。[冻结输入](runner.py)取自 `be5cfb157fbe`，包括四份主体、一份依赖和两份旧通道工程。工具核对七个源文件的 SHA-256。输入的命名冲突在内存中构造，临时目录承载编译产物。试验本身不修改 Rust 前端、原工程及原型关键字表。

**建议保留当前保留集，先试带作用域检查的建议。** 四例均能提供冲突区间与一个可编译的新名称。通用名字只能保证在当前模块中可用，具体任务中仍以 `launch`、`pop`、`lane`、`take` 等有明确含义的名字为准。端口改名会影响调用者和工程接口，默认拒绝。两种放宽方案只在 Python 原型上运行。8c 复核 Rust 接受旧通道、拒绝重名并能编译按作用域改名后的语句。

## 从仓库根复测

使用 Python 3.10+ 标准库。离线单测重建冲突、拒绝条件、归档中的位置与原文。短测另需 Rust release，核对编译器原始错误、修复建议和硬件图。完整试验另查四种输出和映射，无需调用外部 EDA 工具。

```sh
python3 -m unittest discover -s experiments/round2/names -t .
cargo build --release --locked
python3 -m experiments.round2.names --quick --check
python3 -m experiments.round2.names --check --json target/round2-names.json
```

[原始归档](results.json)保留第二轮的诊断和程序摘要。[8c 增量](channels-8c.json)单独记录通道与本次编译器摘要。`--check` 对四个命名冲突沿用原档，对两个通道使用增量，只排除可能随构建环境变化的编译器摘要。短测的 `outputs` 为空，不能据此签收映射。

## 观察到的差异

| 冻结源与冲突 | 当前 Rust 的 E_NAME 区间 | 工具建议 | 替换处 / 涉及行 | 限定上下文 | 移除七个全局保留词 |
| --- | --- | --- | ---: | --- | --- |
| [Cordic](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/dsp/Cordic.xdl#L17) 的 `launch` → `accept` | 17 行 [13,19) | `accept_data` | 5 / 5 | 接受 | 接受 |
| [Rle](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/rle/Rle.xdl#L19) 的 `pop` → `send` | 19 行 [13,17) | `send_data` | 5 / 5 | 接受 | 接受 |
| [Quant](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/conv/Quant.xdl#L3) 的 `lane` → `channel` | 3 行 [37,44) | `channel_data` | 5 / 3 | 接受 | 接受 |
| [Window](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/window/Window.xdl#L24) 的 `take` → `from` | 24 行 [13,17) | `from_data` | 9 / 9 | E_NAME | 接受 |

行列从 1 开始，结束列不含在内。前三例复用[已有反例](../../../docs/language-feedback.md#补充反馈的验证边界)。第四例是新增的流控局部绑定冲突。表中后两列的“接受”只表示候选解析成功。四份冲突源码直接交给 Rust 均被拒绝。

1. **保持现状，补诊断。** [工具](./__init__.py)从 Rust 实际的 `E_NAME` 提取冲突词，要求报错区间指向唯一声明。用原型表达式图追踪同一绑定的引用，核对全部同名标记，排除语句关键字、注释与更长标识符。建议使用 `_data` 后缀，已占用时递增编号。修复只在内存中生成。重复声明、标识符已占用、另一作用域同名、失效区间和未申明调用边界的端口均拒绝。Quant 仅在独立顶层配置显式启用输入改名，不改写 [Writeback](../../../examples/conv/Writeback.xum) 的实参。
2. **限定上下文。** 仅在 `let` 声明与 `bit` / `uint` 数据输入声明中允许 `send`、`accept`、`channel`，相应引用通过已声明绑定解析。沿用原型的通道声明、发送和应答规则。混合用例 `let send = valid_in` 后写 `send link(send)`，只改声明和括号内的引用。错误时钟域仍报 `E_CDC`。
3. **缩小全局保留集。** 在原型的所有名称槽位放行这三个词及 `from`、`to`、`async_fifo`、`event_bridge`。旧语句仍按原语法消费。这还允许把通道本身命名为 `send`，形成 `send send(valid_in)`。此处第一处是操作，第二处是通道。限定上下文会在第 8 行第 13 列拒绝通道重名，改名工具也拒绝把通道当作局部数据修复。对照见[单测](test_names.py)。

[事件桥](../../../examples/storage/event.xum)与[异步 FIFO](../../../examples/storage/async_fifo.xum)的默认参数工程在两种放宽方案中都与原型的全部解析结果相同，含通道类型、方向、载荷和关键字位置。第二轮时 Rust 在两份原文第 8 行第 5 列均返回 `E_SYNTAX`。

## 8c 通道兼容性复核

Rust 现已接受两份冻结原文。核对硬件图中的五个信号，两个 `link.ready` 属于 `src`，两个 `link.valid` 和 FIFO 的 `link.data` 属于 `dst`，类型及第 8 行 [13,17) 声明位置与原型一致。原四例的诊断、改名建议、归一化硬件图和 36 份产物摘要保持不变。

另在两份原文中各引入 `let send = valid_in` 并让后面的 `send` 语句引用它。Rust 在第 11 行 [13,17) 拒绝声明，工具只改声明及第 12 行 [19,23) 的操作数。修复后的 Rust 硬件图中，`send_data` 的唯一引用在第 12 行 [19,28)。把通道自身改名为 `send` 时，第 8 行第 13 列仍报 `E_NAME`。此处核对语法、归属和位置，跨时钟交付另由通道回归验证。

## 成本和适用范围

- 四例共涉及 24 个标记、22 行。指定原有项目名作为替代时，工具恢复四份源文件的每个字节。另测自动建议，并对 Rle 加测目标语言保留词 `alias`。共 9 个版本，归一化后 Rust 硬件图与相应原文一致。归一化只消去该绑定的名字、限定名和列区间，保留行号、作用域、连接、宽度、算术与状态。
- 实际重新导出 36 份文件。逐个检查 SV、V、字级和门级的声明及 `netmap`，再用 `--verify-map` 核对四份对应产物。两种 RTL 均按转义标识符输出 `alias`。只改局部名也会改变文本与映射。这里的比较限于身份和命名，未重新仿真、综合、映射器件、测量资源与时序。
- `20365c2` 的工具主体 129 行，运行器和入口 189 行，离线测试 126 行。复用原型解析器，工具仍需扫描并检查完整模块。只支持上述数据声明和一层无参数、已检查的叶模块，未处理包、外部约束或全工程自动改名。未测交互时延、独立迁移及人和 AI 的首次修改成功率。
