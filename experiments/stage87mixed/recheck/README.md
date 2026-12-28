# 87c　共载两窗后的同预算复测

[首组](../../../docs/stage-87c.md)保留原有未通过判定，归档 SHA-256 为 `b3a8b997877434c44fb7f96f5a283ac8ff2720e7adea8ea9e37bdaf88a1701c8`。在第二组启动前登记以下条件。

- 等 90d 计时结束并收到串行窗口通知，启动前立即读取 Linux 一分钟负载。仅当该值严格小于 12 时启动第二组，记录启动检查的时间和系统负载。若没有满足条件的窗口，记录未执行。开始后的负载与调度等待分窗报告，保留全部轮次，即使负载随后回升也不截取样本。
- 重用 [3eca1ef3 的采集程序](../__main__.py)和[同一合同](../README.md#样本与判据)，只改输出路径。核对首组与复测的四个程序摘要、输入、控制回复、计时请求及预期摘要完全一致。CPU 10、12 各 102 轮，五组各三方，每个进程七次请求。长请求逐轮墙钟与子进程 CPU、每个位置的 P95 和累计峰值用相同门槛分别重算。第二组单独给出结论，不合并样本，不修改默认值。
- 风险重复采用 **同 CPU、同轨迹、同请求位置、同指标** 的精确交集。分列两组皆越线、首组独有、第二组独有。另列同一轨迹、位置、指标在第二组两个 CPU 都超线的情况。若某项改在另一 CPU 越线，仅标作换窗出现。长项未超过基线波动的判据单列，不与短请求和峰值风险混合。未重复越线不能证明风险已消失。

## 复算与再次采集

```sh
python3 -m experiments.stage87mixed.recheck
python3 -m experiments.stage87mixed.report experiments/stage87mixed/recheck/samples.json.gz
python3 -m unittest discover -s experiments/stage87mixed -t .
```

复算先核实两组归档的程序、环境、输入和回复身份，以及准入记录与两次计时的先后。再分别重建完整预期并计算两份判决。换窗出现属于第二组独有项的子集，第二组两窗都出现的项目另列，不另加计数。

后续再次采集时，准备[同一批程序](../README.md#从仓库根复测)，另行安排无其他正式计时的窗口。下面使用独立输出目录，负载不满足条件时直接退出。

```sh
python3 - <<'PY'
import json, os, sys, time
from pathlib import Path
folder = Path("target/stage87c-recheck")
folder.mkdir()
gate = dict(time_ns=time.time_ns(), load1=os.getloadavg()[0])
if gate["load1"] >= 12:
    raise SystemExit("load >= 12, no launch")
(folder/"gate.json").write_text(json.dumps(gate, sort_keys=True)+"\n")
os.execl(sys.executable, sys.executable, "-m", "experiments.stage87mixed",
         "target/stage87b", "target/p83build/one/dist/kit/xdl",
         "target/p83build/one/jit/release/xdl", "--out", str(folder/"samples.json.gz"))
PY
python3 -m experiments.stage87mixed.recheck target/stage87c-recheck
```
