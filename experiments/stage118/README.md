# 检查引脚和观察内部寄存器

从仓库根使用 Python 3.11+，`bin` 指定开发版 `xumi`。独立公开验收用 `90e451d3` 的默认 release。触发、交付、比较和覆盖都读上升沿前的值；记录从复位拍 1 开始。默认同步高复位 `rst`，可用 `--reset` 改名。所有激励是只含 `inputs` 的 JSONL；首拍必须复位。数据使用已知的非负位型，`sint` 也不转为负整数。

```sh
bin=target/release/xumi
d=experiments/stage118/cases
python3 -m xumi_tools properties "$d/dispatch.xum" --compiler "$bin" \
  --stable offered grant retire_id --cancel clear --formal sv
python3 -m xumi_tools properties "$d/pixel_delay.xum" --compiler "$bin" \
  --past code pixel --cycles 2 --trigger good --cancel clear --formal gates
```

用同一组引脚和同一条规则做仿真时，将 `--formal sv` 换成 `--sim 输入文件`。下例为两项队列的跟踪方式，正式判据和实际反例见[公开工程](cases/)。

```python
import json
from pathlib import Path
from xumi_tools.properties import Ordered, replay

command = ["target/release/xumi", "experiments/stage118/cases/dispatch.xum"]
rule = Ordered("issue_id", "retire_id", accept="accepted", deliver="retired",
               within=3, cancel="clear")
data = Path("experiments/stage118/tickets.jsonl").read_text()
rows = [json.loads(line)["inputs"] for line in data.splitlines()]
report = replay(command, rule, rows, probes=("dispatch.count",))
print(report["status"], report["delivered"], report["pending"])
```

- `AssertPin(signal, equals=1, trigger=(), reset="rst", cancel=None)`：所有触发位为 1 时断言同拍引脚等于指定的非负位型。省略触发时逐拍检查，不能给定超出该引脚位宽的值。CLI 为 `--assert PIN [--equals N] [--trigger PIN]`。
- `Ordered(in_id, out_id, accept, deliver, within=None, reset="rst", cancel=None)`：`accept` 和 `deliver` 各是单比特端口名，或按逻辑与组合的非空端口名列表。每次交付按 FIFO 顺序取走一笔先前已接受的编号，然后才登记同拍新接受。允许编号重复，不允许空队直通。若要求 `within=N`，接受后第 1 到 N 拍均可交付；第 N 拍仍未交付即错。CLI 为 `--ordered IN_ID OUT_ID --accept PIN... --deliver PIN... [--within N]`。结果包括 `accepted`、`delivered`、`cancelled`、`pending`（按次序的未决编号）和 `peak`（最大在途数），首错时只计此前的合法传输。
- `Stable(valid, ready, fields, reset="rst", cancel=None)`：有效且未就绪时，下一拍必须仍然有效，且每个载荷字段的值不变，即使下一拍已经就绪。CLI 为 `--stable VALID READY FIELD...`。
- `Past(source, destination, cycles=1, trigger=(), reset="rst", cancel=None)`：触发时采集源，在恰好 N 拍后的沿前与同宽目标比较。CLI 为 `--past SRC DST --cycles N [--trigger PIN]`。重复的触发条件取逻辑与。省略触发时持续检查所有已有完整历史的采样，结尾不产生新义务。
- `Cover(pins, reset="rst")`：统计所有选定端口均为 1 的事件，结果为 `hits` 和 `first_hit`。CLI 为 `--cover PIN...`。未命中不是证明。
- 复位或 `--cancel` 高电平取消历史或在途事务，优先于该拍交付、检查及新触发。单独的覆盖检查只受复位屏蔽。编号错配、额外交付和到期未交付分别为 `order`、`unexpected`、`deadline`。首差 `first` 含 `sample`、`triggered_at`（无对应接受时为 null）、`phase`、`signal`、`reason`、`expected` 和 `actual`。无预期事务或缺少实际交付时，相应编号为 null，不能用 0 填充。首差为 null 时仍要检查 `status`。
- 可选 `probes` 需要 Icarus，按逻辑路径选择内部信号。返回 `report["probes"]["signals"]` 的源码信息及 `samples` 数组，逐拍给出 `sample`、`before`、`after`。首拍沿前为 null。CLI 可多次传 `--probe TOP.PATH`，也可只用探针而不传规则。
- `sampled`、`covered`、`observed`（只观测）分别报告已核对、已命中和已观测，退出 0。未触发 `not_triggered`、有未完成义务 `pending` 和未实际判定（如全部取消）`unobserved` 均退出 3。`counterexample` 退出 1，输入与工具错误退出 2。形式检查对 `AssertPin`、`Past`、`Stable` 和原有 `Response` 可用，其余只做仿真。
