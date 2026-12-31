# 51　Xumi 默认语言、标准库与工程验收

**默认程序支持局部类型、定宽移位、位串重复和全积。** [标准库](../experiments/stdlib/std/README.md)从 6 组 10 个公开组件扩展到 14 组 45 个。库用普通 Xumi 编写，沿用用户库的显式导入和身份检查。可从[全积和字段读写](../examples/word_view/ProductView.xum)直接试用。模板、记录、枚举和有限事务检查由配套工具提供。

## 按工程问题查能力

按[第 45c 阶段的八项验收](stage-45c.md#有限验收范围)整理。每项以对应报告列出的输入和错误为界。原始复现、旧实现拒绝和测不到的项目仍保留。

| 问题 | 可用入口和判据 | 适用范围 |
| --- | --- | --- |
| 1　合法输入与误编译 | [44a](stage-44a.md)拒绝四种可令注释吞掉驱动的行分隔符。[44b](stage-44b.md)修正嵌套条件和常量诊断。[44c](stage-44c.md)消除同名库的导入顺序依赖。[43](stage-43.md)采纳显式局部类型 | 继续检查重复驱动、字面量越界与工程修改后恢复。缺类型的两个算术输入不能从输出猜位宽 |
| 2　定宽算术 | [加减、补码、幅值](stage-46d.md)、[移位和重复](stage-48.md)、[精确全积](stage-50.md)、[动态位段与循环移位](stage-48e.md) | 比较完整距离，调用者决定掩码。外层的位型仍为无符号。ORC 任一中间值超过 128 位即拒绝 |
| 3　批量实例与相邻接线 | [expand](stage-47a.md) 从模板生成普通 Xumi，六组输入共 5,917 拍。错误回指模板及展开位置 | 静态选择仅处理展开期量，信号选择保留电路成本 |
| 4　字段、端点和编码 | [records](stage-47b.md)检查布局、方向及独立端点意图。[enums](stage-47c.md)拒绝重码与漏分支，运行期给出非法标志 | 生成后仍用普通 bit 和 uint。两种同宽接口接反需要独立意图，非法编码恢复由调用者决定 |
| 5　组件复用 | [catalog](stage-46f.md)核验 63 个库文件。[双别名工程](stage-47f.md)对照共享定义、逐实例状态、私有成员和变更锁。[流控复用](stage-46g.md)对照两种用途的停顿和容量 | 组合变换继续使用参数模块。未增加纯函数语法。库接口仍为试用，未将协议策略加入语言 |
| 6　时序和器件 | [三级与四级流水](stage-41bind.md)、[两域事件和队列](stage-46e.md)、[存储和器件切换](stage-42b.md)、[实际端点](stage-51timing.md) | 保留反压、误切、镜像变化、模型缺口和负裕量。数字模型验证不包含板上电气行为 |
| 7　可重放验证 | [contracts](stage-47d.md)检查实际时钟与相位。22 条轨迹分别为正常覆盖 4、失配 11、前提缺失 5、末尾未完 1、载荷未知 1 | 有限轨迹不能推断无界正确。[时序归纳](stage-41proof.md)与[未知值反例](stage-42four.md)另列 |
| 8　多文件编辑 | [选区格式化](stage-45fmt.md)、[定义、引用及改名预览](stage-47e.md)检查未保存文档、遮蔽、锁和过期输入。独立修改见 [45](stage-45ai.md)、[48](stage-48ai.md)、[50](stage-50ai.md) | 预览限定导入简称和已展开的非顶层模块。每轮两题四份首稿，重放单列。没有真人评审数据 |

这些结果对应已登记的故障和候选，无法证明所有可能的源码都没有缺陷。后续出现新的复现，先通过[反馈清单](language-feedback.md)和最小失败例区分语言、库、工具或工程的责任。

## 门级结构、面积与实际时序

- [全积](stage-50hw.md)从串行部分积改为分层压缩，长进位采用前缀网络。65×65 双全积的通用门级从 638 降至 34 层，组合单元 19,935 → 20,428。40 档中 21 档变浅，15 档不变，4 档变深。地址与滤波两项分别由 44、42 层下降到 27 层，交付拍数不变。
- [保留工程](stage-50hold.md)的 13×9 直接门级从 57 降到 26 层，实际 iCE40 映射多 34 个 LUT4。20 份映射共核对 45,060 个观测点。[配对修改复测](stage-50ai.md)中，相对同结构普通库，72 对里 61 对单元更少、58 对层数更少，仍有两对更深。
- [UP5K 寄存全积](stage-51timing.md)的六份映射分别穷举 65,536 对输入，功能通过。四份逻辑电路的内部建立检查覆盖 16/16 个输出寄存器，报告 28.573～42.310 MHz，均未达 50 MHz。两个 DSP 电路覆盖 0/16，频率不可判。没有外部 I/O 预算。通用组合级数不能用作器件频率。
- [完整分派器](stage-41.md)仍未满足 2 ns 慢角建立约束。[目标选择](stage-42paths.md)在 46 组中有 36 组数字回放、布线和端点检查均通过，4 组 HX1K 超容量，6 组 ECP5 原生块 RAM 缺模型。选择分布式存储必须重新综合与验收。Vivado 约束仍待独立环境。

## 同一版编译器的合并检查

Rust 源码与测试冻结在 `26dc4db8419de585bf92121306c0e3f367453fb261e3d065ca05011123c09040`。Linux x86-64，Rust 1.99.0，LLVM 21.1.8，Python 3.14.4，Icarus 12.0，Yosys 0.52。[各程序摘要](../experiments/stage51/SHA256SUMS)逐份保存。与[第 49 阶段](stage-49.md)相比，常规测试也在 release 模式执行。六种构建均通过格式和严格 Clippy 检查，分别实跑通常忽略的 10 项。多个构建共享测试，不累加。

| 构建 | 常规通过 | 另跑通过 |
| --- | ---: | ---: |
| 默认 | 387 | 10 |
| 关闭默认特性 | 380 | 10 |
| 双 RTL 试验转发 | 387 | 10 |
| 字级试验转发 | 387 | 10 |
| 两种转发和 LLVM ORC | 406 | 10 |
| LLVM ORC | 406 | 10 |

另对三个兼容开关分别关闭默认特性，8、4、3 项通过。默认程序通过第五阶段 52 项及补充验证。四种存储构建各自使用 SV、Verilog、字级、门级，分别回放 66 档、12,621 个样本和 8 项故障，包含综合前后。两种转发选项仍默认关闭。[器件切换](stage-42b.md)、[逐步四态差异](stage-42four.md)、[位操作硬件](stage-48hw.md)和[普通库调用](stage-48e.md)另用合并版核对，故障、拒绝和缺项须与记录一致。

完整 Git 副本 `fa00fe6` 内使用同一版默认程序运行[Python 测试](../experiments/stage51/results.json)，510 个模块共 2,153 项，六组均完成。对应的 Rust 源码、依赖和测试与冻结版一致。长日志留在本地构建目录。

## 重建与试用

从仓库根运行以下命令。仅运行默认编译器和自带库无需 Python、LLVM 或第三方 HDL。

```sh
cargo build --release --locked --bin xumi
target/release/xumi examples/word_view/ProductView.xum \
  --library-root stdlib --sim examples/word_view/short.jsonl
python3 -m xumi_tools catalog check --std
python3 -m xumi_tools catalog show --catalog experiments/stdlib/catalog.toml std.words.XWindow -P W=65 -P N=7
```

[手册回归](../experiments/stage51/snippets.py)直接从[语法手册](syntax.md)提取 `Align` 和 `Gain`，避免重抄示例。用 `python3 -m experiments.stage51.snippets` 跑解释器，另加 `--jit 路径` 跑 ORC。每个引擎分别穷举 8,192 和 4,096 组，逐项比对补码和向下取整。在临时副本中将算术右移换成逻辑右移，或把补码乘法换成无符号乘法。两引擎分别在第 4,100 和第 2 组报沿后首差。

[本地打包](../experiments/stage18/__main__.py)从 Git HEAD 取出源码，使用默认特性和静态 C 运行库。修订 `5df5423` 的包摘要为 `8d71e691c7b5e351a252f15255c6e65c764d7d8c00d295a41be5ddc856b85128`。包内含独立编译器、库源码、示例和清单。ORC 及 Python 工程工具另从源码运行。此包仅供 Linux x86-64 本地试用，未发布稳定版本。

[穷举脚本](../experiments/stage51/__main__.py)解包后复核清单、全部 63 份库源和实际顶层。以整数模型计算补码、除二向下取整与位段更新，遍历 65,536 组输入，含越界写。默认解释器、显式 ORC 与空环境静态解释器分别以 1、7、256 条组批，逐条核对。三份程序的 IR、网表映射及四格式文件一致，每种产物在综合前后均独立通过全部输入。见[归档](../experiments/stage51/view.json)。更换修订或构建时 `--compare` 单列身份差异，仍要求产物和观察结果逐项相同。

在完整历史的干净副本运行[六构建脚本](../experiments/stage51/rebuild.sh)。准备上述工具、Clang、LLD、GNU time、readelf 及 Rust 的 x86_64-unknown-linux-gnu 目标。首行给出结果目录。可选的 `CARGO_TARGET_DIR` 会按特性再分目录。脚本包括第五阶段、全部 Python 模块、打包和穷举，外部器件与专项硬件报告按上文各入口单独复测。

```sh
work=$(mktemp -d)
git clone --no-hardlinks . "$work/src"
cd "$work/src"
export LLVM_CONFIG=llvm-config-21
sh experiments/stage51/rebuild.sh
```
