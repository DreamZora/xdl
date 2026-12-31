# 43　合并验收与局部结果类型的采纳

**默认构建允许显式局部类型。** 修订 `abea642` 包含 [44a](stage-44a.md) 的注释和声明修复、[44b](stage-44b.md) 的类型与常量诊断、[44c](stage-44c.md) 的库身份检查和默认特性 `local-types`。在完整 Git 历史的干净副本重建。该版本是本次兼容性判断的终点。之后新增的库和语言候选单独验证。

## F15 的决定

1. [12c 最小例](stage-12c.md)和[新边界](stage-45a.md)验证了局部选择需要目标类型。常量按声明检查，嵌套选择可用同一目标。两个未定宽的算术操作数仍无宽度，拒绝编译。
2. [公开工程](stage-round2.md)覆盖存储控制与数值量化。新双路过滤器三档共 3,614 拍，两种写法的硬件资源相同。[旧版第三轮](stage-round3.md)的失败仍计入原试验。
3. [第三轮新工程](stage-45hold.md)经 `43a38db` 登记、`abea642` 冻结、`18ae7af` 解封，数码管扫描首试 1,812 拍及 120 次硬件核对通过，26 个触发器、144 个组合单元。节点数从 156 降到 145。旧构建拒绝冒号，原有源码仍可用。
4. [独立修改](stage-45ai.md)共两道配对题、四份首稿，隐藏结果和 256 次硬件重放均通过。本阶段用默认程序重新核对存档作答。重放没有增加独立样本数，尚无证据推断修改速度或真人表现。

据此采纳可选的 `let name: bit = expr` 和 `let name: uint[W] = expr`。未标注的规则不变。旧开关 `experimental-local-types` 是兼容入口，关闭默认特性可验证旧语法。未引入隐式截断、全局反向推断、运行期宽度或额外寄存器。

## 合并后重新执行

| 构建 | 常规 Rust 测试 | 大规模和外部输入 | 选择的输出 |
| --- | ---: | ---: | --- |
| 默认 | 372 | 10 | 未开启转发 |
| 无默认特性 | 369 | 10 | 未开启转发 |
| 双 RTL 转发、字级转发 | 各 372 | 各 10 | 两个隔离构建 |
| ORC、ORC 加两套转发 | 各 391 | 各 10 | 两个隔离构建 |

六份[程序摘要](../experiments/stage43/SHA256SUMS)分别对应构建与测试。全部通过 Clippy 严格检查，另复核旧开关、阶段 5 和[全部 471 个 Python 测试模块](../experiments/stage43/results.json)的 1,986 项测试。表中第二列不含另行启用的 10 项。不同配置重复的测试不累计为新的独立用例。
- [存储与系统归档](../experiments/stage43/merge.json)复核了四套程序、四种输出、36c 至 40b。双 RTL 开关各改变 16 份源码，字级改变 17 份，门级均未改变。另测独立组包工程。
- [完整调用者](stage-41.md)重新做 12 份映射、226,728 次建立和保持检查并回放。12 次误切全部被发现。重新执行[单步证明](stage-41proof.md)和[绑定错拍验证](stage-41bind.md)。仍有 2 ns 慢角违例，未宣称调用者收敛。
- [重建目标](stage-42paths.md)后重新核对位置、频率、镜像与路径，再以这次的模型和程序验证[项目选择](stage-42b.md)和[交付物被替换](../experiments/stage43/delivery.json)。46 个选择中 36 项可交付、4 项超容量、6 项缺功能模型。重放[四态综合差异](stage-42four.md)能重现首差。缺模型和未知位差异都不能转为通过，默认输出保持不变。

## 从完整历史复跑

在仓库根准备 [45a 的旧编译器](../experiments/stage45a/README.md#从仓库根复测)目录 `XUMI_45_BASE`、[41a 工艺库](../experiments/stage41a/README.md#从仓库根复测)和 [42b 工具](../experiments/stage42paths/README.md#复跑)。导出路径均用绝对路径。使用 Rust 1.99、LLVM 21、Icarus 12 和 Yosys 0.52。脚本汇集本轮分开运行的命令，按完整版本复核需保留 Git 对象。只在新副本执行。

```sh
script="$PWD/experiments/stage43/rebuild.sh"
work=$(mktemp -d)
git clone --quiet --no-hardlinks . "$work/src"
(cd "$work/src" && git checkout --quiet --detach abea642 && sh "$script")
```
