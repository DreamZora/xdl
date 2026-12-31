# 78　部分未知值穿过组合函数和标准库

**F47 位于标准库。** `1.0.0-rc.1` 解包程序与包内的 `XMaskMerge` 一起使用时，已知写掩码可能选中了新值，输出仍为未知。解释器、Verilog 和 SystemVerilog 三路一致地违反逐位替换合同。保持程序、输入和工具不变，显式传入修正后的源码库，八种宽度都恢复预期。原 RC1 包继续保留这个错误。

## 一位就能复现

[最小激励](../experiments/stage78lang/one.jsonl)从未复位的寄存器开始。第一个事件保持时钟低，掩码和新值都为 1。第二个事件只将时钟拉高。[电路](../experiments/stage78lang/Masked.xum)并排输出直接选择和库结果，沿上用直接选择更新寄存器，以免旧库的错误污染后续输入。

| 事件 | 旧值 | 独立预期 | RC1 库 | 修正库 | 两版 changed |
| --- | --- | --- | --- | --- | --- |
| 上电，时钟低 | X | 1 | X | 1 | X |
| 首个上升沿后 | 1 | 1 | 1 | 1 | 0 |

原库使用 `prior ^ ((prior ^ replacement) & mask)`。当旧值未知时，两处 X 的异或仍是 X。即使完全选中已知新值，结果也会丢失。修正库直接选择新旧数据，并保留两个候选都为 1 时的确定结果。这里的 `changed` 表示选中位是否存在差异。只要有一位确定不同就为 1，全部选中位确定相同或掩码全零则为 0，其他情况为 X。不能把新值已知等同于一定发生变化。

## 独立对照结果

[预登记](../experiments/stage78lang/README.md)为 `8e168151`。使用修订 `ef9672ee` 的解包程序（摘要前缀 `3ce5676c`）与 Icarus 12.0。分别归档[包内库 e24ffbb6](../experiments/stage78lang/rc1.json)及[修正库 1544c3dc](../experiments/stage78lang/fixed.json)。每个设计测 1、3、63、64、65、127、128 和 129 位，逐一验证签名，解释器使用显式事件及已知位掩码。Verilog 和 SystemVerilog 分别用 2005、2012 模式回放。外部输入全已知，X 来自同步复位前的寄存器。

- 掩码设计中，1 位和 3 位分别穷举 8 和 512 组已知旧值、新值、掩码组合。另有上电、部分已知、复位与写入同沿的输入。共 3,864 个观察事件，旧库在 22 个事件中丢失 580 个已知位，修正库为零。每份实现单独核对，数量不按三路累加。两版 `changed` 都给出 3,072 个 0、784 个 1 和 8 个 X。
- [组合设计](../experiments/stage78lang/Compose.xum)另有 3,864 个事件。三路都与逐位预期一致。包括 63 个寄存器部分已知的事件，49 次移位移出全部未知位。三位输入 `1xx` 右移三位后为 `111`，乘以三位补码 −1 得到 `000001`，原三位字加一回绕到 `000`。
- 枚举的三个成员从 0 开始编码。未分配的 `11` 出现 287 次，编码原样保留且有效性为 0。`1x` 出现 29 次，能确定与首个成员 `00` 不等，无法判定有效性。另有 21 次全未知。打包顺序逐位核对，调用者未指定无效码替代策略。
- 混用同宽异名枚举、缩窄局部标注、捕获端口、错误返回类型均按预期行列及诊断码拒绝。将补码乘法改为无符号或将算术右移改为逻辑右移，事件 4 就有差异。交换枚举分支在事件 8 首次改变打包位和有效性。三路都检测到这三个可编译的错误。

这里检查的是综合前数字语义。较大宽度只用固定边界与定种子向量，未穷举。没有向数据引脚注入 X 或 Z，没有验证未知掩码、目标映射、ORC、布线或板级行为。未知控制经过综合后的差异另见 [F31](stage-42four.md)。

## 从仓库根复测

Python 3.11+ 与 Icarus 12.0。离线单测只读仓库文件，用[逐位模型](../experiments/stage78lang/__init__.py)重建历史失败与修正结果，不依赖编译产物。完整复跑指定 RC1 解包程序、显式库根和新输出目录。令 `kit` 指向 RC1 解包目录。以下旧版命令在[更名前的检出](https://github.com/DreamZora/xumi/tree/v0.1.0a1)运行。

```sh
python3 -m unittest discover -s experiments/stage78lang -t .
d=$(mktemp -d)
"$kit/xdl" experiments/stage78lang/Masked.xdl --library-root "$kit/stdlib" \
  --events experiments/stage78lang/one.jsonl --known-bits
python3 -m experiments.stage78lang --compiler "$kit/xdl" --library-root "$kit/stdlib" \
  --expect-rc1 --out "$d/old" --compare experiments/stage78lang/rc1.json
python3 -m experiments.stage78lang --compiler "$kit/xdl" --library-root stdlib \
  --out "$d/new" --compare experiments/stage78lang/fixed.json
```

`--expect-rc1` 只在已知程序、已知库且八种配置均命中原错误时接受复现，报告保留 `contract_failed`。去掉此选项，用旧库运行将非零退出。旧库也可用 `git archive ef9672ee stdlib | tar x -C "$d"` 恢复，再指定 `--library-root "$d/stdlib"`。用含中文与空格的路径复跑，历史结果相同。各配置目录保留 `events.jsonl`、逐事件输出、无源码注释的双 RTL 与测试台。对新程序使用新目录并省略 `--compare`，不要将程序身份变化当作行为失败。
