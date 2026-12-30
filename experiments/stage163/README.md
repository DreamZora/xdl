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

## 只用 xdl 复现一次漏检

在仓库根使用本次构建。原工程与方案均为只读。公开六拍看不到停采清空，额外探针在第 5 拍沿后观察到 `yr` 应为 0、实际为 14。第一条分析命令因此退出 1；第二条只用现有工程、计划和报告重放，成功退出 0。

```sh
x=target/release/xdl
h=experiments/stage156hold
a=$h/answers/press/review/3
d=$(mktemp -d)
set -- mutants "$a/press.xdl" --lib "$a/press_lane.xdl" --lib "$h/press/sample_delay.xdl" \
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

隔离区只挂载给定的 `xdl`、必要运行库和临时测试工程。宿主按[既有独立期望](../../docs/measurements/ai-edits/guard/matrix.csv)逐例核对 `detected_by`、`exposed_by`、行为首差拍号和漏检名单。仅六拍时，不附预算的两份多余状态稿没有行为反例，列为未决；不能因它们通过采样就推断等价。仅在有界求解的进程中加入 Yosys，使用复位一拍为测试，核对求解器额外发现的差异。重放报告的进程没有求解器。
