# 把两组同为 11/12 的漏检分开

参考是第 156 阶段[转发器](../stage156hold/answers/hub/review/1/)和[压机](../stage156hold/answers/press/review/3/)已经满足新要求的正确稿，分别保留 14、17 位逻辑状态。按[原始故障及逐项预期](../../docs/measurements/ai-edits/guard/README.md)从每份正确稿各做六个独立修改，两个超范围变体不计入。编译失败不能记为发现故障。

## 固定基线

从仓库根运行，`base` 为 `4a0af7b5` 的普通优化构建。宿主 Python 3.10+ 在临时目录还原两份正确对照和 12 个变体，逐一核对能否编译、五条轨迹的首差或成功拍数、来源检查和逻辑寄存器位数。使用原生 `--sim`、`wiring check` 和 `diff`，不用待验的变异分析。

```sh
python3 -B -m experiments.stage163.baseline "$base"
```

| 公开检查 | 在 12 个可编译变体中应检出 | 应特别核对 |
| --- | ---: | --- |
| 六拍 | 6 | 两份多余状态稿均通过行为检查 |
| 六拍、来源及预算 | 8 | 来源错误 `wrong_input` 与行为重合；`duplicate_state` 和 `extra_state` 仅由预算拦下 |
| 上一行加三档各 257 拍 | 11 | 仍漏 `hold_during_clear` |
| 改用定向六拍、来源及预算 | 11 | 仍漏 `five_only` |
| 定向组再加 W=1 的 257 拍 | 12 | 两个正确参考都不能误拒 |

原六拍和定向六拍都使用默认宽度。三档按转发器 W=1、5、9，压机 W=1、4、9，由[独立模型](../stage156hold/oracle.py)给出。对照的额外六步有界等价在默认宽度、W=1 应分别发现 9、10 个行为错误；状态预算不靠输出差异判断。定向样本是公开回归，不代表自然错误分布。

## 只用 xumi 复现一次漏检

在仓库根使用本次构建。原工程与方案均为只读。公开六拍看不到停采清空，额外探针在第 5 拍沿后观察到 `yr` 应为 0、实际为 14。第一条分析命令因此退出 1；第二条只用现有工程、计划和报告重放，成功退出 0。

```sh
x=target/release/xumi
h=experiments/stage156hold
a=$h/answers/press/review/3
d=$(mktemp -d)
set -- mutants "$a/press.xdl" --lib "$a/press_lane.xdl" --lib "$h/press/sample_delay.xum" \
  --plan experiments/stage163/priority.json
"$x" "$@" > "$d/result.json" || test "$?" = 1
"$x" "$@" --replay "$d/result.json"
```

[计划](priority.json)的 `tests` 是实际验收，`probes` 用于暴露盲区。要拦住这份错稿，把 `stall` 移入 `tests`，重新执行分析。修改文件后须生成新报告。

## 同一程序隔离验收

Linux x86-64，宿主需要 Python 3.10+ 和 bubblewrap。可选参数 `--yosys` 显式指定 Yosys（本机 0.52），另验默认参数和 W=1 的六步等价。示例中第二条已包含第一条的检查，按需选一条。

```sh
python3 -B -m experiments.stage163 "$x"
python3 -B -m experiments.stage163 "$x" --yosys "$(command -v yosys)"
```

隔离区只挂载给定的 `xumi`、必要运行库和临时测试工程。宿主按[既有独立期望](../../docs/measurements/ai-edits/guard/matrix.csv)逐例核对 `detected_by`、`exposed_by`、行为首差拍号和漏检名单。仅六拍时，不附预算的两份多余状态稿没有行为反例，列为未决；不能因它们通过采样就推断等价。仅在有界求解的进程中加入 Yosys，使用复位一拍为测试，核对求解器额外发现的差异。重放报告的进程没有求解器。

## 冻结候选的实际结果

`e6a0d7ef` 在隔离区实测依次检出 **6、8、11、11、12 份**。两个正确参考在五套检查中均通过，附加来源与预算时也未误拒。原六拍加预算与来源后，转发器漏 `drop_tail`、`five_only`，压机漏 `drop_clear`、`hold_during_clear`。再加原三档长轨迹只漏停采清空，改用定向六拍则只漏非默认宽度。

停采清空探针保留第 1、3、4、5 拍，第一次失配从第 5 拍移到第 4 拍沿后，信号、输入、期望 0 和实际 14 不变。用普通模拟重新检查缩短后的正确稿，再用 V1 独立核对故障稿首差，结果一致。把报告中缩短后的实际值改成 13，重放退出 2。这里只验证了缩减，不声称最短。

Yosys 0.52 六步检查在默认宽度给出 9 份行为反例，W=1 给出 10 份。移除求解器后两档反例均由同一程序复现。其余 `bounded` 结果只涵盖指定窗口。

## 反馈、显式时钟与求解状态

在相同隔离环境中运行；不传 `--yosys` 时仅省略第三项。

```sh
python3 -B -m experiments.stage163.modes "$x" --yosys "$(command -v yosys)"
```

- [双执行器](../stage146/README.md)的 B 回执误翻最低位。计分器在第 12 拍看到 35，缩到四拍仍看到 35；末拍送回的是重新计算的 35，没有沿用正确版的 34。
- [双钟 RAM](../stage152/README.md)的整字写覆盖高位。只查低位的公开断言通过，独立日历在 16 条路径中有 8 条失败。显式电平轨迹先写 2，再只把低位改成 1；第 7 个事件读数应为 3、实为 1。两类探针定位到同一漏检；反馈和双钟两份报告均已脱离求解器重放。
- 一个组合输出从 `a` 改为 `!(!a)`，只有一行测试时为 `unknown`。Yosys 0.52 组合证明后为 `equivalent`。求解进程限时 1 ns 时为 `timeout`，两种未决状态均不算检出。

原生接口和各状态的适用范围见[第 163 阶段](../../docs/stage-163.md)。
