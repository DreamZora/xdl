# 第 165 阶段：已知首稿失误的定向补验

以[原记录](../answers/attempts.jsonl) `cdfa150f` 中首稿出错的三道题作公开回归。旧程序为 `e5c589e8` 普通优化构建，对照改进用法查询和诊断后的普通优化构建。两组都使用原辅助流程，唯一指定的变量是程序版本。不改变题面、可见材料、完整公开行为、接线与状态预算、隐藏输入、评分器或时间边界。不提供额外语法提示。此试验不新增保留工程，也不改动[原判定](../../../docs/stage-165-hold.md)。

每一对用两个不继承历史的会话，每题三对，共 18 份新作答。下表是预先固定的派发次序，编号用于查找原任务，不复用旧会话或旧稿。每轮可并发派题，配对内先派箭头左侧，再派右侧。

| 轮次 | 分区许可 | 东口优先级 | 来源压缩 |
| --- | --- | --- | --- |
| 1 | 17 旧→新 | 12 新→旧 | 13 旧→新 |
| 2 | 28 新→旧 | 29 旧→新 | 33 新→旧 |
| 3 | 49 旧→新 | 45 新→旧 | 48 旧→新 |

从首次读题前开始计时，15 分钟、首稿后最多两次公开修正。公开通过即收卷，原[独立计分器](../judge.py)通过单向通知验收每稿。记录首稿通过、预算内完成、修复轮数、首份独立正确稿的验收时刻与 `explain` 非零退出次数。失败和超时留在分母；时间差只列双方成功配对。重复作答不增加题目数。

## 派题与复验

以下旧版交叉检查使用改名前的 `7eaade15` 工作树及列出的两套程序。当前 Xumi 的诊断检查见[盲测回归](../../through165/README.md#按盲测留下的诊断复查)；`feedback.hardware` 仅在临时目录将旧版答卷映射到 `.xum`，不改写原件。

在仓库根设置旧、新两个 `xdl` 解包程序路径 `old`、`new`。宿主用 Python 3.10+ 运行[相同的派题和计时协议](../README.md#盲测计时)，包括原程序的 `--compact --limit 64`、`--full` 和按需补读。两个计分进程各自独立，不向会话提供结果。

```sh
w=$(mktemp -d)
python3 -B -m experiments.stage165.feedback create "$old" "$new" "$w/p"
python3 -B -m experiments.stage165.judge "$old" "$w/p/a" & a=$!
python3 -B -m experiments.stage165.judge "$new" "$w/p/b" & b=$!
# 等两个计分器都输出 ready 后派发上表中的目录：a 为旧版，b 为新版。
# 收齐 18 份后执行：
for lane in a b; do printf 'finish\n' > "$w/p/$lane/notify"; done
wait "$a" && wait "$b"
python3 -B -m experiments.stage165.feedback collect "$w/p" "$w/answers"
```

[定向结果](../../../docs/stage-165-feedback.md)对应 [旧程序](original/attempts.jsonl)、[修订程序](revised/attempts.jsonl)及[逐次记录](samples.csv)。`queries` 包含主动的 `explain --help` 查询；`missed` 为 `explain` 退出码非零的次数。目录下 `版本/题号/稿号/` 只含本题允许改动的文件，其他文件及激励从原工程加载。

[旧版 17 号首稿](original/17/1/zone_row.xdl)归档时只去掉第 15 行逗号后、换行前的一个 ASCII 空格；两版均对归档文本重新验收通过。

从仓库根按另一程序交叉核对所有封存稿，`old`、`new` 仍为两套普通优化版。交叉检查只比较实际编译、公开及独立验收结果，诊断正文允许改变。

```sh
python3 -B - "$old" "$new" <<'PY'
import json, sys
from pathlib import Path
from experiments.stage165.judge import verify
from experiments.stage165.replay import public

for name, exe in (("original", sys.argv[2]), ("revised", sys.argv[1])):
    folder = Path("experiments/stage165/feedback") / name
    for line in (folder / "attempts.jsonl").read_text().splitlines():
        row = json.loads(line)
        for mark in row["events"]:
            if mark["action"] != "submit":
                continue
            archive = folder / row["id"] / str(mark["number"])
            args = (Path(exe).resolve(), row["domain"], row["task"], archive)
            public(*args, mark["passed"])
            actual = verify(*args)
            assert all(actual[k] == mark["independent"][k] for k in ("compiled", "ok")), archive
PY
```

## 复查通过的作答实际生成了什么硬件

从仓库根运行，`jit` 指向 `0e280ba2` 的静态 ORC 解包程序；需要与[原整机复测](../README.md#独立复验)相同的宿主工具。各组的程序计时不包括这次收卷后的检查。

```sh
python3 -B -m experiments.stage165.feedback.hardware "$jit" > "$w/hardware.jsonl"
```

[实测](hardware.jsonl)按题目和源码去重：18 份终稿有 17 个不同版本，重复源码保留两份路径。每个版本按原独立判据检查三档参数、解释器和 ORC，以及双 RTL 和两级 RTLIL 综合前后的全部观测。控制工程的 `hardware` 和互连工程的 `costs` 分格式列出触发器、组合单元和最长组合逻辑级数。单独的仲裁器探针 `schedule_samples` 不是额外的工程配置。
