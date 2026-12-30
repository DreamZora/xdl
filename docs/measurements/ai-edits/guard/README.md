# 四拍就能看见的清空错误

压机右路先存入 9，停采时清空一拍，再恢复采样。清空应优先于保持；若把清空写在使能分支内，旧值 9 会在第 4 拍沿后漏到 `yr`。原来的[独立激励](../../../../experiments/stage156hold/oracle.py)连续清空八拍，使能隔拍有效，下一拍已补清，三档各 257 拍都没看到这次错误。

从仓库根运行，使用程序 `4a0af7b5` 的普通优化构建。两次都用[正确终稿](../../../../experiments/stage156hold/answers/press/review/3/)，只在临时副本中交换优先级。第一份应通过，第二份应退出 1，报 `E_MISMATCH: sample 4 phase=after signal=yr expected=0 actual=9`。

```sh
x=target/through156/accepted/default/kit/xdl
h=experiments/stage156hold
a=$h/answers/press/review/3
p=docs/measurements/ai-edits/guard
w=$(mktemp -d)
sed 's/flush ? 0 : (en ? d : sample)/en ? (flush ? 0 : d) : sample/' \
    "$a/press_lane.xdl" > "$w/press_lane.xdl"
for lane in "$a" "$w"; do
    "$x" "$a/press.xdl" --lib "$lane/press_lane.xdl" \
        --lib "$h/press/sample_delay.xdl" --sim "$p/press/witness.jsonl"
done
```

也可用 Yosys 0.52 做六步有界等价检查，读取 `equivalence.status`，此例为 `counterexample`。参考必须满足新需求，不能拿未改的起始设计判定新功能。状态为 `bounded` 仅表示窗口内未发现反例。

```sh
"$x" diff "$a/press.xdl" "$a/press.xdl" --json --equiv --equiv-depth 6 \
    --equiv-yosys "$(command -v yosys)" \
    --old --lib "$a/press_lane.xdl" --lib "$h/press/sample_delay.xdl" \
    --new --lib "$w/press_lane.xdl" --lib "$h/press/sample_delay.xdl"
rm "$w/press_lane.xdl"
rmdir "$w"
```

## 如何核对检出数

[矩阵](matrix.csv)只统计 `scope=inside` 且 `case!=correct` 的 12 份可编译错稿：10 份功能错误、2 份逻辑状态超预算。两份正确对照和两份超出允许修改文件范围的变体另列。定向激励是在已知故障类型后挑选的，检出比例不代表真实 AI 错误分布。

在[原工程](../../../../experiments/stage156hold/)的临时副本中，用[转发器终稿](../../../../experiments/stage156hold/answers/hub/review/1/)或压机终稿替换同名文件。对每个 `case` 从正确终稿重新开始，在[改法清单](mutations.jsonl)指定的文件中按顺序将每对旧文本换为新文本，各只匹配一处。按[审阅步骤](../../../../experiments/stage156hold/README.md)用原工程取快照（转发器查 `wire_a`，压机查 `yr`）。定向组另将原计划各项的 `sim` 改为对应的[转发器](hub/directed.jsonl)或[压机](press/directed.jsonl)六拍输入后再取快照。

- `public`、`directed` 为默认宽度的原六拍、定向六拍；`hiddenN` 为 `rows(task, N)` 的 257 拍。记录首差拍号（从 1 起），0 表示未见失配，空白表示未测。其余判定列用 1 表示检出、0 表示未检出。
- `standalone` 合并公开行为、`wiring` 来源检查和 `over` 状态超限。行为检出 6 份，来源检出的 1 份与行为重叠，另有 2 份由预算拦住，共 8 份。`bits` 是 `xdl diff` 报告的逻辑寄存器位数，转发器上限 14、压机 17，不代表综合面积。
- `focus`、`full` 是局部与全量审阅；`*_warning` 记录未受合同约束的改接，不算拒绝。两者与分开调用逐例一致；替换六拍后 `directed_standalone`、`directed_local`、`directed_full` 均检出 11 份，只漏掉仅默认宽度正确的 `five_only`。`multi` 再加 `hidden1` 检出全部 12 份。
- `original_hidden` 合并三档独立行为；`all_original` 再并入 `standalone` 后检出 11 份，漏掉的是 `hold_during_clear`。`sat_default` 和 `sat_1` 为默认宽度和 `-P W=1` 的有界结果，各检出 9 和 10 份功能错误。
