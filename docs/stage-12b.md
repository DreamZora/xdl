# 12b 跨实例首差追踪

[F01、F04、F10、F17、F19](language-feedback.md) 的共性问题是观测位置与实际驱动可能相隔多个实例和时钟沿。保留原有诊断，另提供 [Python 查询工具](../xumi_tools/trace/__init__.py)。它从实际硬件 IR 提取静态候选。哪一拍、哪个端口和哪些位出错，要由实际回放与独立判据确定。是否应该接到另一个同宽端口，仍要查接口合同。

[验收登记](../experiments/stage12b/README.md) 在 `a5a2b7d`，实现及单测在 `dc0cb2a`，[复测程序](../experiments/stage12b/__main__.py) 在 `85fb713`。基线为 `f3d6050`，实际编译器、输入、正常轨迹摘要、各故障首差、覆盖与停止原因见[结果](../experiments/stage12b/results.json)。

## 查询一次首差

从仓库根运行。以下用第四轮双通道题的原始带错版本。Python 3.10+，仅用标准库。

```sh
cargo build --release --locked
mkdir -p target/stage12b
p=experiments/round4/repair/sources
for kind in ir netmap; do
  target/release/xumi "$p/Pair.xum" --lib "$p/Slot.xum" --lib "$p/Join.xum" \
    --emit "$kind" -o "target/stage12b/pair.$kind"
done
python3 -m xumi_tools.trace target/stage12b/pair.ir --netmap target/stage12b/pair.netmap \
  --path offer --sample 3 --phase after --edge rising --expected 1 --actual 0 --limit 12
python3 -m xumi_tools.trace target/stage12b/pair.ir --path Pair.aw.data \
  --sample 3 --phase after --bit 4 --direction downstream --json
```

第一条查询从 `Pair.offer` 沿 [Join](../experiments/round4/repair/sources/Join.xum) 第 6 行看到 `pair & ready`。沿 `Pair.merge.ready` 回到 [Pair](../experiments/round4/repair/sources/Pair.xum) 第 9 行和顶层 `sink_ready`。同一行的 `a_ok`、`d_ok` 分别返回两个槽的 `full` 和 `valid`。能看见两槽的更新逻辑，也不能由此断言这次差异由槽的同拍替换造成。第二条从地址槽寄存器第 4 位向下游追，保留完整路径和各次引用的源区间。

- 只有顶层信号可以省去顶层名。可用 `--mismatch err.txt` 代替路径、拍号、相位、预期和实际值，读 `--sim` 的数字型 `E_MISMATCH`。也可仅按路径和样本查结构。样本从 1 起，默认沿后。组合设计沿用 `--sim` 的 after 标签，不虚构时钟。可用 `--edge` 断言 IR 的上升或下降沿。
- 数字默认为全已知。部分已知可传 `--actual '{"value":85,"known":85}'` 或 `--actual 0bx1x1x1x1`。未知位在数值中必须为零。分别输出两侧均已知的值差掩码 `data_diff` 与已知性差掩码 `known_diff`。只有整口 `null` 时缺少位信息，须取 `--events --known-bits`。给出 `--bit` 时只查指定差异位，最低位为 0。
- 每个 `#编号` 都可经父行回到查询起点。位集合以十六进制掩码打印。拼接、切片和按位运算按位置传播。加减保留进位或借位的候选位，比较保留操作数，选择同时保留条件和两条分支。不会用未知的运行值剪掉分支。广度优先按实例、信号、样本、相位和位去重，同一位只给出一条到达路径。
- 沿后寄存器回到本沿之前的 D、时钟与复位。沿前 Q 回到前一次沿后的 Q，输入和组合信号不自动跨沿继承。只适用于每个样本正好一次有效沿的单钟同步设计。没有执行动态复位或分支筛选。多域、双沿、异步复位和锁存器拒绝推算。存储读口显示模式、读写位置与初值摘要，在这里停止，不连接到假定的上次写入。正向也不跨越存储。
- 默认向上游查 48 行、最多回看相邻 1 拍。`--direction downstream` 反向查使用者，向后看同样数量的样本。可调 `--limit 1..4096` 和 `--history 0..32`，`stopped` 分别报告行限、历史界限、初始状态与存储边界。限额只约束查询输出，建图仍须装下 IR 与展开的层次，超过 20,000 个实例路径拒绝。
- `--netmap` 可选，用于交叉检查层次、源位置、位宽及驱动和输入连接的引用，JSON 同时给出映射中的门级线名和行。只检查这些结构信息可能无法发现同位置常量变化。复测时重新编译同一源码并核对输入摘要。检查外部映射和后端文件请另用编译器 `--verify-map` 和对应的 `--verify-*`。

## 回放与覆盖

四题按原题公开激励与修正版重放 `--sim`。五组工程从各自的独立判据生成时钟电平，用 `--events --known-bits` 检查每拍沿前、沿后的全部输出。首次复位之前没有判据时只查格式。首个错误以原有端口顺序为准。9 组正常输入合计 4,702 个样本，25 个故障的首差均吻合。

每题选首差端口中最低的差异位。默认查询后另测最多 4,096 行和相邻 3 拍。查询时不提供原设计或改动位置。事后按文件和驱动根表达式所在行比对，每处改动至多计一次。对同一行包含多个引脚、多个拼接字段的歧义例再核对相关位或端口，记录为 `required_field`。这项统计描述候选覆盖，无法衡量根因识别率或节省的调试时间。

| 输入 | 正常样本 | 重现首差 | 默认覆盖改动 | 扩展覆盖改动 |
| --- | ---: | ---: | ---: | ---: |
| [跨文件四题](../experiments/round4/repair/README.md) | 142 | 4/4 | 4/8 | 5/8 |
| [FFT](../experiments/fft/README.md) | 1,610 | 5/5 | 5/5 | 5/5 |
| [排序网络](../experiments/sortnet/README.md) | 650 | 2/2 | 0/2 | 2/2 |
| [路由](../experiments/noc/README.md) | 296 | 5/5 | 5/5 | 5/5 |
| [视频](../experiments/video/README.md) | 508 | 6/6 | 5/6 | 6/6 |
| [收发帧](../experiments/mac_frames/README.md) | 1,496 | 3/3 | 3/3 | 3/3 |

**相同首差可以有不同来源。** FFT 两例均在第 3 拍沿后出现 `spectrum` 从预期 `0x0002000200020002` 变成 `0x0001000100010001`。截断版的第 0 位路径没有 `sr.add_lane.nearest`，缩放来自第 2 拍。取错拍的版本仍有 nearest，并从 `half1` 回到第 3 拍的 scale，同时第一级使用第 2 拍的 scale。这些结构差别可以指导核查舍入和采样关系。

**同一行也可能是不同路径。** 排序网络第 50 行同时传入 key 和 pad，只计 `Sort8.lane5.pad`。反序故障只计能到达 rank 所在位的路径。路由第 5 拍沿后 `present` 的第 2 位沿 `two.ready` 返回同拍沿前 `ready` 的第 1 位，合同要求第 2 位。视频停顿故障在第 90 拍沿前，坐标漂移在第 94 拍沿后，后者可回溯到第 93 拍沿前的 `window.take`。收帧校验遗漏在第 158 拍沿后改变 `rx_good`，按引脚检查保留这次差异。

**未覆盖的三处改动。** 首次错误选通与 Mask 第 7 行的半字分支不在同一根操作符行。符号阵列只在下行第 0 位有首差，同一行第 16 位的符号扩展不计入。帧末的首差是 last，另一个 done 驱动不在上游。每题单凭首差均不能排除其余故障。另以真实 RAM 部分写入验证第 6 个事件的整体 `null` 对应逐位 `value=known=0x55`，与全 1 比较只有已知性掩码 `0xaa` 不同。

从仓库根复测，先构建上面的 release。11 项单测和 25 项故障回归均通过。此次未重测 ORC、RTL、综合后网表、调试耗时和人工修复。编译器默认诊断保持不变。

```sh
python3 -m unittest discover -s experiments/stage12b -t .
python3 -m experiments.stage12b --compiler target/release/xumi --verify
```
