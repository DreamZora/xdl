# 复查 AI 修改试验

[调研结论](../../ai-edit-efficiency.md)使用仓库 `2b786899` 和程序 `4a0af7b5`。查[压机与 RV32 的题面、原答和评分](drafts/README.md)，或[重放四拍清空故障、核对错稿矩阵](guard/README.md)。旧文件及行号按上述修订解释。下列命令从仓库根运行，`x` 指向[解包的开发版](../../../experiments/through156/README.md)，也可将其换成本机指定的绝对路径另测。

## 拆开一次审阅的用时

压机题的工作副本用原工程建快照，`ok/` 存放正确终稿。以下六条命令对应 [rr.csv](measure/rr.csv) 的 `sim`、`wires`、`diff`、`context`、`focus`、`full`。先看六拍均匹配、来源检查通过、新版 `register_bits=17`，再看两种审阅的 `review.status=checked` 和实际选择。

```sh
x="$PWD/target/through156/accepted/default/kit/xdl"
h=experiments/stage156hold
w=$(mktemp -d)
cp "$h"/press/* "$w/"
mkdir "$w/ok"
cp "$h"/answers/press/review/3/*.xdl "$h/press/sample_delay.xdl" "$w/ok/"
(
    cd "$w" || exit 1
    "$x" ok/press.xdl --lib ok/press_lane.xdl --lib ok/sample_delay.xdl --sim public.jsonl
    "$x" wiring check wiring.json ok/press.xdl --lib ok/press_lane.xdl --lib ok/sample_delay.xdl
    "$x" diff press.xdl ok/press.xdl --json --old --lib press_lane.xdl --lib sample_delay.xdl \
        --new --lib ok/press_lane.xdl --lib ok/sample_delay.xdl
    set -- assist press.xdl --lib press_lane.xdl --lib sample_delay.xdl --review review.json --path yr
    "$x" "$@" > snap.json
    set -- "$@" --baseline snap.json --replace press.xdl=ok/press.xdl --replace press_lane.xdl=ok/press_lane.xdl
    "$x" "$@"
    "$x" "$@" --full
)
```

- Linux x86-64，Ryzen 9 7945HX，分别固定逻辑核 10 和 12，后台负载未隔离，不清页缓存。每窗每题普通优化构建 18 轮、静态 ORC 构建 12 轮，均用默认解释器。另取原审阅开发程序 `9bc33dcd`，仅在核 10 对压机测三轮模拟、建快照与审阅。没有旧程序时保留原读数。
- 正式采样前建一次快照。按上述六项循环轮换起点，每轮换满一圈反转方向，两核起始方向相反。用单调时钟从启动到进程退出并收齐输出计 `ms`，不含宿主解析；`size` 是标准输出字节数。按核、题、构建、操作取中位数。`three` 是同轮前三项求和，状态上限由宿主判断。转发器题使用[另一份终稿](../../../experiments/stage156hold/answers/hub/review/1/)，查 `wire_a`，预算 14 位。
- [trace.csv](measure/trace.csv) 是另行插桩的压机调用。在命令前加 `strace -yy -ttt -T -s 0 -e trace=openat,close,read,readlink -o trace.log`。用打开自身、关闭自身、打开主源码三个调用的起始时间求相邻间隔及总跨度。普通、静态构建每操作各三次，旧开发程序一次。
- [scale.csv](measure/scale.csv) 用[控制工程](../../../experiments/stage153/control/)的 `N=98`。先把 `bucket.xdl` 的 `count +% step_in` 改成减法，草稿恢复原加法。`--path value --limit 64`。按 `value/owner/ack/fault` 分四项，每项仅标注同名输出供筛选，实际比较所有预期。[参考模型](../../../experiments/stage153/control/oracle.py)的随机种子依次为 153～156，各取前 64 或 260 拍；短组前缀相同，长组随机尾部不同。每窗每档交错 12 对，局部选 1 项、全量 4 项。

## 为什么第 7 拍错了却找不到第 122 行

[rv.csv](context/rv.csv) 和 [local.csv](context/local.csv) 分别用[中断与陷阱](../../../experiments/r6b/traps/check.py)的 9 个替换和[本地故障表](../../../experiments/r6b/local/faults.py)的 11 个替换。每次从原文件开始，按 `plan().rows` 或 `prepare()[0]` 取独立预期。用 `--sim` 核对首差，再以同一激励建快照。以下以 `miss_x5` 为例，Python 3.10+ 只在宿主整理原试验输入、读取结果。

```sh
python3 -B - "$PWD/target/through156/accepted/default/kit/xdl" <<'PY'
import json, subprocess, sys, tempfile
from pathlib import Path
from experiments.r6b.local.check import prepare
from experiments.r6b.local.faults import FAULTS
from experiments.r6b.traps.check import SOURCES

name, old, new, _ = FAULTS["miss_x5"]
with tempfile.TemporaryDirectory() as d:
    for source in map(Path, SOURCES):
        text = source.read_text()
        (Path(d) / source.name).write_text(text.replace(old, new) if source.name == name else text)
    with (Path(d) / "replay.jsonl").open("w") as f:
        for i, (pins, post, pre) in enumerate(prepare()[0]):
            row = {"inputs": pins, "expect": post}
            if i:
                row["before"] = pre
            print(json.dumps(row, separators=(",", ":")), file=f)
    (Path(d) / "plan.json").write_text('{"tests":[{"name":"trap","sim":"replay.jsonl"}]}')
    args = [name]
    for source in SOURCES[1:]:
        args.extend(["--lib", Path(source).name])
    result = subprocess.run([sys.argv[1], *args, "--sim", "replay.jsonl"],
                            cwd=d, capture_output=True, text=True)
    assert result.returncode == 1 and "sample 7 phase=after signal=rd_data expected=10 actual=0" in result.stderr
    for cap in (64, 192, 512):
        out = subprocess.check_output([sys.argv[1], "assist", *args, "--review", "plan.json",
                                       "--path", "rd_data", "--limit", str(cap)], cwd=d)
        lines = json.loads(out)["review"]["context"]["lines"]
        print(cap, any(r["file"] == name and r["line"] == 122 and new in r["text"] for r in lines))
PY
```

预期依次为 `False`、`False`、`True`。[汇总表](context/recall.csv)只用 `focus=signal` 的行，排除从全部输出出发的 `all`。按信号上限分组，累加命中数，按文件和行号去重计位置，其他列取中位数。默认上限 192。完整报告含结尾换行；`flat_bytes` 按每行 `文件名:行号: 原文` 加换行；`source_bytes` 和 `full_source_bytes` 只算去重行和全部源码的原文字节，不含换行。各 JSON 子项按紧凑 UTF-8 计算。

[ctrl.csv](context/ctrl.csv) 在 N=3、5、98 下改变查询起点与上限，命中指摘录里出现 `bucket.xdl:4`。这次从原加法改成减法，四项共用对应配置的轨迹。在 N=98、起点 `value` 下，第 5 拍沿后应为 9、实际 7。对 `review.diff.changes` 按除 `path` 外全部字段分组，本例只有[一组](context/diff-folded.json)。按 `paths` 顺序为每个路径复制其余字段并将 `paths` 换为单值 `path`，与原报告 98 项逐项相同。紧凑 JSON 长度不含文件末尾换行。
