# 同层局部绑定和状态方程

[两种公开写法与原始反例](public/README.md)以第 156 阶段程序 `4a0af7b5` 为基线。该版需要先写完所有实例和绑定，再写状态更新与驱动。原有结构可表达同一电路，但无法保留一个已经写好的输出段并在它之后单独添加下一段计算。

只做语句顺序的对照，不改参数类型。以下最小正例应保留两个原有寄存器，同时采样对方的旧值。前三个上升沿后输出应依次为 `(0,1)`、`(1,0)`、`(0,1)`。旧程序应在 `let` 处报 `E_SYNTAX`。

```sh
d=experiments/stage158order
"$x" "$d/swap.xdl" --sim "$d/swap.jsonl"
```

必须拒绝：在局部值定义前读取它、跨同步块直接读取局部值、条件展开未选分支中的定义泄漏、环路、重复 `next` 或输出，以及把状态操作放在组合或静态生成块中。原有合法的跨实例输出引用必须继续工作。沿前、沿后和复位均按旧语义；硬件检查和独立保留题见[验收登记](../through165/README.md)。

## 复查原封不动的首稿

仓库根运行。宿主需 Python 3.11+，`jit` 为启用 LLVM ORC 的 `1f646f1b`。只核对解释器时去掉 `--orc`。完整工程的独立输出和综合回放见[公开复查](public/README.md#从仓库根复查)。

```sh
python3 -B -m experiments.stage158order.drafts "$jit" --orc >target/drafts.jsonl
cmp experiments/stage158order/drafts.jsonl target/drafts.jsonl
```

[复查程序](drafts.py)按编号恢复[压机原稿](../../docs/measurements/ai-edits/drafts/README.md)，每份先跑默认六拍。通过者用 W=1、4、9 各 257 拍逐项核对行为、实例与撤回，另跑停采清空四拍；[结果中的 `pass`](drafts.jsonl)列出三档逻辑状态位数。`syntax` 为首条语法拒绝，不检测后续行为。不要用组合了配置类型候选的程序覆盖这组独立读数。
