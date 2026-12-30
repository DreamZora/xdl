# 两次独立首稿试验

2026-12-30，仓库 `2b786899`，程序 `4a0af7b5`，默认优化构建。每份作答独立开新会话，不继承设计上下文，只交一次，不反馈编译或验收结果。下列编号均从 1 起。重放旧答案只核对记录，不增加试验样本。

## 压机：同一题换一条提示

按[派题顺序](first-protocol.txt)做三轮，每轮四组各一次。三份 XDL、两份合同和六拍激励均取自[原始工程](../../../../experiments/stage156hold/press/)。仅改[题面](../../../../experiments/stage156hold/press/task.md)：

- A：原文，保留错误提示。
- B：将 `FLAG: nat = 0`、`if FLAG == 1` 分别替换为 `FLAG: pos = 1`、`if FLAG == 2`。
- C：在 B 的“旧编译入口”前插入“同步块顺序：先声明 reg，再写 let、inst 和静态 if/for，之后才写 next、drive。”
- N：删掉 A 从“提示：”到“旧编译入口”前的全部文字。

[逐稿判定](first.csv)中 `nat`、`post_next` 描述实际源码，`diag` 只记第一个错误。8 份失败稿都把分支放在 `next` 后，其中 3 份先报 `nat`、2 份报 `generate`、3 份报 `if`。公开通过的 4 份再查 W=1、4、9 各 257 拍、状态路径、未保存修改、撤销与冷构建，并另测停采清空。

[原答](first.jsonl)中 `right` 是顶层第 9 行，`lane` 是整个子模块，均含原换行。仓库根下用 Python 3.10+ 还原并核对一份（末尾参数为编号；Python 只用于宿主复查）：

```sh
python3 -B - "$PWD/target/through156/accepted/default/kit/xdl" 1 <<'PY'
import json, subprocess, sys, tempfile
from pathlib import Path
from experiments.stage156hold.checks import score

exe, n = sys.argv[1:]
rows = Path("docs/measurements/ai-edits/drafts/first.jsonl").read_text().splitlines()
answer = json.loads(rows[int(n)-1])
src = Path("experiments/stage156hold/press").resolve()
with tempfile.TemporaryDirectory() as tmp:
    p = Path(tmp)
    top = (src / "press.xdl").read_text().splitlines(keepends=True)
    top[8] = answer["right"]
    (p / "press.xdl").write_text("".join(top))
    (p / "press_lane.xdl").write_text(answer["lane"])
    subprocess.run([exe, "press.xdl", "--lib", "press_lane.xdl",
                    "--lib", src / "sample_delay.xdl", "--sim", src / "public.jsonl"],
                   cwd=p, check=True)
    print(score(exe, "press", p, mapped=False))
PY
```

## RV32：先给全部源码还是首差摘录

[协议](repair-protocol.txt)预选 6 个故障，每题两组各一次。[题目记录](repair-tasks.json)保存共同要求、文件名、首差、注错行和聚焦组行号（闭区间）。在[七个原文件](../../../../examples/rv32/)中按[评分表](repair.csv)的 `file:line` 换入 `broken` 得到故障工程。按 `index` 取[原答](repair.jsonl)对应行，用 `text` 换回一行。`loc` 检查位置，`exact` 对照未注错行（忽略首尾空白）；`traps`、`pipe` 分别记录[中断 700 拍](../../../../experiments/r6b/traps/check.py)和[本地握手 321 拍](../../../../experiments/r6b/local/check.py)独立回放。

`hit` 指聚焦摘录是否含故障行，两组共用。完整组读全部；聚焦组先读 `focus` 所列行，再按需读余行。按文件名、行号排序，每文件写一次 `--- 文件名 ---`，每行写 `行号: 原文`，均以 LF 结束。`bytes` 是初始源码展示的 UTF-8 字节数；若会话自报 `expanded`，则 `seen` 再加上余行 `rest`（含重复文件头）。完整组余行文件只有一个换行，不计入 `seen`。这些读数不含题干、诊断或工具 JSON，不能换算模型 token。

## 历史配对索引

[15 对修改](paired-edits.csv)来自第 137～140、144、145、148 阶段。路径相对仓库根，`evidence` 行号按 `2b786899`；增删行数对比起点与终稿。两组比较各题的旧写法和候选写法，不比较辅助工具。唯一需要修订的是[显示板掩码](../../../stage-139-lists-hold.md#第四轮升级显示板)。
