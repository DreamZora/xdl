# 第 92 阶段　跨文件复用、接线检查与标准库

以下按收录时的组件名记录结果。当前调用请看[小写命名与迁移](../stdlib/README.md#组件改名与迁移)。

主分支完成[第 91 阶段提出的三项工作](stage-91.md#建议的下一步)。使用当前仓库构建的 Rust 程序，配合当前标准库。1.0.1 的程序、库和发布附件保持不变。

## 对写工程的影响

| 需求 | 已提供 | 边界 |
| --- | --- | --- |
| 多个模块维护相似的接口或计算 | 记录、枚举、方向接口和纯函数保留在各模块内。需要共同演化的逻辑可[封装为模块](stage-92-wrappers.md)并显式例化 | 库只导出模块。已放弃原生共享声明，`#use` 从正式工具移除，仅保留[历史实验](stage-92-declarations.md) |
| 找出同宽数据或控制信号接错 | [接线检查](stage-92-wiring.md)按工程清单比对端口方向、位宽、来源和生成下标，报告使用和定义位置 | 需要独立写出意图。没有列入清单的连接，以及分频、优先级和时序等行为仍要单独验证 |
| 复用组合与时序部件 | [正式库](../stdlib/README.md)从 2 个键、3 个组件扩充到 4 个键、6 个组件，提供[组合示例](../examples/std/Blend.xum) | 每个模块独立定义参数关系与已验证配置。没有新增按库名判断的编译器分支 |

```sh
cargo build --release --locked --bin xumi
x=target/release/xumi
d=experiments/stage91/composition/fixture
"$x" wiring check experiments/stage92/wiring/pipeline.json \
  "$d/Top.xum" --library-root "$d/blocks" --library-root "$d/storage" -P W=3 -P N=3
"$x" catalog check --std --library-root stdlib
"$x" examples/std/Blend.xum --library-root stdlib --sim examples/std/blend.jsonl
```

**先区分规则是否应当一起变化。** [两个工程的五个实验模板](stage-92-sharing.md)生成了与手写版逐字节相同的 Xumi。6 组参数、15 个编辑状态、60 次硬件回放通过。[反向试验](stage-92-sharing.md#反向试验)发现，要求传感器和地址窗同时包含上限时，单改传感器会错 288/4,096 组。如果只有传感器应该包含上限，统一修改也会错 288 组。两种编辑的顶层签名相同，模板检查无法判断意图。

**模块边界由工程选择。** 规则相同的两个模块各自例化一个私有组合模块，10,816 组输入的结果和通用综合成本与局部写法相同。另一组流水线改按字段接线后保留了实例层次和寄存器路径，但丢失中间接口分组。需要该检查时可保留局部接口声明。接口重排会改变双 RTL 的按位置端口顺序。

**接线证据和行为证据互补。** 三个工程的 6 处同宽错接均通过原有编译，接线工具全部检出，仿真暴露 5 处。UART 队列输入错接在 33 拍短测中没有暴露。分频条件偏一不改接线，第 21 拍才有行为差异。三种合法重排及逐次恢复通过。工具不靠信号名猜测握手关系。

## 三项库选择

[候选快照](../experiments/stage92/candidate/) `9f303f4d` 保留首次实现。[正式库](../stdlib/std/) `e7146ae8` 收录相同的三个接口，掩码和延迟分别采用 `4cb40083` 与 `34b3450e` 的实现。依据是明确的硬件行为、跨工程可用性和可复查的成本。库供显式选择，已有项目没有统一改写。

- **[XRoundEven](stage-92-round.md)** 保留进位和舍入损失标志。先舍入再按需要接 XNarrow。10 组参数覆盖半值、极值和进位。2,698 个已知输入一致。6,200 个含未知位的输入未发现错误确定位，部分结果比枚举所有补全更保守。完整卷积和定时发送分别跑 6,770、4,100 拍。对照同样保留进位的 27 位手写版，卷积的 Verilog 综合多 18 个组合单元，另外三路持平。
- **[XMaskMerge](stage-92-mask.md)** 分离逐位合并、变化标志和提交策略。14 种位宽各版本合计 28,184 组，GPIO 组合单元从手写 122 到初版 250，再回到 122。64 位的两轮解释回放相对初版慢约 15%。[独立字典](stage-92-maskhold.md) 73 位主任务完成 2,315 拍，通用组合单元比手写多 219 个，ABC 后少 42～96 个。追加的 32 和 61 位属于公开重放。超过 64 位仍可例化，向量写法控制展开量，不承诺面积或速度收益。
- **[XDelay](stage-92-delay.md)** 整链按使能推进，用于帧标签和排序元数据。去除先拼接再丢弃的高位后，保持寄存器数和引脚行为，恢复 6 例原本被中间值卡住的 ORC 执行。32 例、47,098 个事件在解释器和四种输出综合前后通过，28 例另通过 ORC。4 例实际状态超过 128 位，ORC 拒绝。一级 64 和 65 位都能执行，两级 64 位有 130 位真实状态。

[兼容性实测](stage-92-integration.md)涵盖库更新、撤回、参数和源码切换、缓存复用、解释与 ORC。旧模块调用不必改写，使用 `std.numeric` 的锁需随索引更新，回退同时恢复旧根和旧锁。跨编译器比较时另注意 [SV 实参位宽修复](stage-92-port-widths.md)会改变生成文本与映射。`e6f26189` 改进了局部类型、声明顺序、纯函数返回记录取字段的提示，保留错误码与原位置。

## 保留工程和独立修改

1. [编码尺校准回执](stage-92-hold.md)预先固定任务、参考和故障。首次三组件组合通过功能验证，但双 RTL 通用单元由 174 增至 193。公开后正式版回放相同的 84 路、每路 10,456 拍，结果为 141 个。两次均为 45 个触发器，四路 LUT4 有增有减。公开重放不增加独立样本数。
2. [成对修改](stage-92-edit.md)的两份首稿都因题面把保留词 accept 用作端口而失败。统一更名后，两稿均通过 3,116 拍和 8 类故障。正式根再验保留原观察值和首差。两份起止记录均为 51 秒，不能判断开发效率。
3. [掩码寄存器新任务](stage-92-maskedit.md)在改进版冻结后另行出题。两份独立首稿通过原始输出和 96 份二态转移证明。8 位复用稿在外部综合后 722 个事件中有 280 个因未知使能偏离预期，执行 `dffunmap` 后直接写出仿真副本可复原。另有 LUT 地址含 X 时丢失部分确定位的现象。[F65](language-feedback.md#f65-未知掩码被提取为寄存器使能后的保持偏差)保留两种现象的边界。不能据此推断所有综合网表的四态行为一致。

真人评审、器件布局和物理时序均未计入本轮结果。未知位与已知位、原始输出与外部模型、默认与可选引擎分别核算。

## 复测

以下命令复核 **XDL 历史结果**，请先用 `git worktree add --detach .worktrees/replay/stage92-b661e4ba b661e4ba` 创建独立检出，在该目录运行。该版的 `.xdl` 库索引、生成名称与诊断是原判据的一部分，不能改用当前程序。现行 Xumi 用本页开头的工程和接线示例。

使用完整 Git 历史。重放已冻结的接口时，从收录修订 `e7146ae8` 提取当时的库，避免与当前入口混用。工程回放需 Icarus、Yosys 与 ABC，ORC 需 LLVM 21。各专项报告给出固定输入、程序摘要和完整复现方法。可从根目录运行下列检查。

```sh
cargo fmt --check
cargo test --locked --all-targets
cargo test --locked --all-targets --features llvm-orc
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked --test port_widths -- --ignored
cargo build --locked --release --bin xdl
cargo build --locked --release --features llvm-orc --bin xdl --target-dir target/stage92/finalorc
x=target/release/xdl
jit=target/stage92/finalorc/release/xdl
old=$(mktemp -d)
git archive e7146ae8 stdlib | tar -x -C "$old"
python3 -m experiments.stage92.integration --compiler "$x" --jit "$jit" --library-root "$old/stdlib"
python3 -m experiments.stage92.sharing --compiler "$x"
python3 -m experiments.stage92.wiring --compiler "$x"
python3 -m experiments.stage92.hold.replay --library-root "$old/stdlib"
python3 -m experiments.stage92.edit.upgrade --library-root "$old/stdlib"
python3 -m unittest discover -s experiments/stage92 -t .
python3 -m experiments.stage34 --jobs 6
```

第 92 阶段归档时，普通程序摘要前缀 `b2cb48346dbc`，选装 ORC 为 `2bffdfcef4dd`。默认全目标通过 525 项，启用 ORC 通过 545 项，重复覆盖不相加。另跑原有 10 项留出检查和新增 1 项外部实参验证。第五阶段 52 项、双 RTL 补充、[源码映射](stage-rtl-map.md)、[网表短测](stage-8a.md)均通过。第 92 阶段 Python 单测 70 项。首次合并复测发现标准目录测试仍预期三项，以及首编日志末行整理时的并发读写，已修正目录断言并在稳定文件集上重跑。最终合并回归覆盖 836 个测试模块、3,482 项，全部通过。
