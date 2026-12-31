# 循环缓存：上升沿写，下降沿读

在仓库根运行。单个 `xumi` 可查[合同](ports.json)与生成电路。复核用宿主 Python 3.10+、
Icarus Verilog 12.0（含 `vvp`）、Yosys 0.52、Linux x86-64 上的 bubblewrap 及用户命名空间。

```sh
cargo build --release --locked
xumi=target/release/xumi
d=experiments/stage132/score
"$xumi" memory "$d/score.xum" --check "$d/ports.json"
"$xumi" "$d/score.xum" -P W=13 --emit sv
python3 -m experiments.stage132.score "$xumi"
```

脚本在空根中执行原生检查、注错、恢复与事件重放，只挂载程序、基本系统运行库和输入。
若传入全静态程序，可再加 `--static` 不挂载运行库。主机根据[独立规则](oracle.py)逐位
检查 9 位和 13 位两组结果。每组 565 个事件，输出 JSON 中 `faults` 记录故障的首差，
`costs` 是各路径的通用门级成本。硬件探针在综合后才引出，读出每位的实际写使能与内容。
另用原端口复验行为，硬件成本按未加探针的网表计算。

[公开的最小例和跨领域对照](public/README.md)另测单侧复位、错误读法、原沿重试与两项应用。
[完整结果](../../../docs/stage-132-score.md)区分可综合的读写语义和仿真中的冲突诊断。
