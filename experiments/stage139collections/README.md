# 让启用表决定生成哪些实例

独立运行只需 `xumi` 和工程的两个源文件。在仓库根执行：

```sh
p=experiments/stage139collections
x=target/release/xumi
"$x" "$p/ring.xum" --lib "$p/lane.xum" --sim - <<'JSON'
{"inputs":{"levels":1,"glare":0},"expect":{"enable":61,"pixels":16}}
JSON
"$x" "$p/watchdog.xum" --lib "$p/timer.xum" --sim - <<'JSON'
{"inputs":{"rst":1,"beat":0,"tick":0},"expect":{"alerts":0}}
{"inputs":{"rst":0,"beat":0,"tick":1},"expect":{"alerts":0}}
{"inputs":{"rst":0,"beat":0,"tick":1},"expect":{"alerts":1}}
JSON
"$x" "$p/watchdog.xum" --lib "$p/timer.xum" --emit sv
```

[光学环](ring.xum)从接缝开始读一圈。低位是最先读到的[像素](lane.xum)，包含检测值和眩光标志。掩码原来只屏蔽 1 号探头。改为屏蔽 4 号并把接缝从 4 移到 5 时，输出从低到高对应 5、0、1、2、3 号，不用另改[扫描次序](plain/ring.xum)。

[看门狗](watchdog.xum)用两块板的配置控制[心跳计时](timer.xum)。高有效同步复位，之后每个上升沿优先处理各自的心跳；只有缺少心跳且 tick 有效时才累加，达到阈值就保持报警。修改东板起始引脚并互换末两路的使能，[手工版](plain/watchdog.xum)需同步修改引脚号和选择表。

## 主机复测

宿主机需要 Python 3.11+、Linux 用户命名空间、bubblewrap、Icarus Verilog 12.0 和 Yosys 0.52。下列第一组适用于同一候选的隔离复测；性能记录另用空闲 CPU，示例固定在逻辑 CPU 6。

```sh
cargo test --locked --test const_collections --test const_tables --test const_lists
cargo build --release --locked --bin xumi
python3 -m experiments.stage139collections --compiler target/release/xumi > target/139collections.json
cmp target/139collections.json experiments/stage139collections/results.json
taskset -c 6 python3 -m experiments.stage139collections.measure --compiler target/release/xumi > target/139samples.json
```

[回放](__main__.py)在无仓库、无 Python 的隔离环境中运行 `--session-v1`，对照[像素真值表](ring.py)和[独立到期时间](watchdog.py)，核对复用、修改、错误、恢复、合法错接、撤销和冷构建。宿主机按[四路硬件判据](../stage121/__main__.py)复核实例与端口。Verilog、SystemVerilog 单独检查语法，RTLIL 与门级 RTLIL 各自转换成仿真副本，四路均在通用综合前后用相同预期回放。详见[生成实例、首错与硬件结果](results.json)。

[计时](measure.py)交错运行两份相同的手写基线与一份集合写法，轮换先后顺序。每份计 102 次，读完整个回复后停止计时，再验收结果。`open` 含新进程启动及首次 32 组仿真；`reuse` 再验同样输入；`error` 至错误回复；`edit` 修正并改变配置后再验 32 组；`emit` 复用该计划再仿真并收齐四种输出。第二个窗口额外计一次 `build`，撤回修改，只重建不仿真也不输出硬件。首次请求以后的步骤均复用同一个常驻进程，不包含独立硬件检查的时间。峰值为该进程的 VmHWM。
