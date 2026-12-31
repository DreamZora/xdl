# 第 131 阶段：三段配置与双槽校准

用两个入口写同一份配置镜像。先复位，再更新 14 号和 37 号分区，镜像应依次为 0、589824、589861。具名口还从应答里读出故障位；第三拍只有 37 号置位。以下命令从仓库根运行，只需要本次构建的 `xumi`。

```sh
xumi=target/release/xumi
d=experiments/stage131hold
"$xumi" "$d/migrated/journal/journal.xum" --lib "$d/migrated/journal/retain_pair.xum" --sim - <<'JSON'
{"inputs":{"rst":1,"we":0,"zone":0,"c37":0,"r37":0,"c51":0,"r51":0,"c14":0,"r14":0},"expect":{"image":0,"faults":0}}
{"inputs":{"rst":0,"we":1,"zone":14,"c37":0,"r37":0,"c51":0,"r51":0,"c14":1,"r14":1},"expect":{"image":589824,"faults":0}}
{"inputs":{"rst":0,"we":1,"zone":37,"c37":5,"r37":4,"c51":0,"r51":0,"c14":0,"r14":0},"expect":{"image":589861,"faults":1}}
JSON
"$xumi" "$d/migrated/mirror/mirror.xum" --lib "$d/original/mirror/cell_pair.xum" --sim - <<'JSON'
{"inputs":{"rst":1,"we":0,"zone":0,"words":0},"expect":{"image":0}}
{"inputs":{"rst":0,"we":1,"zone":14,"words":589824},"expect":{"image":589824}}
{"inputs":{"rst":0,"we":1,"zone":37,"words":37},"expect":{"image":589861}}
JSON
```

## 重放两轮验收

宿主检查使用 Python 3.11+、Linux x86-64、bubblewrap、Yosys 0.52、Icarus Verilog 12.0 与 vvp。综合前，Verilog 和 SystemVerilog 各自独立解析；两份 RTLIL 用 Yosys 转成 Verilog 回放。各自再用 `synth -flatten -noabc` 复查综合后引脚和逻辑。隔离运行只挂载系统运行库、可执行文件、工程源码与向量，检查错接和缺项被拒绝、修复后能重现全部导出与轨迹。

```sh
python3 -B -m experiments.stage131hold target/release/xumi >target/hold131.json
diff -u experiments/stage131hold/results.json target/hold131.json
```

[第三轮判据](spec.md)和[第四轮题面](edit/task.md)按[预登记](../through136/README.md) `8f665307` 隔离准备。2026-12-29 16:53:34 UTC 留存故障与判据，16:55:05 前用基线完成起始源码预检，将保留字 `step` 改为 `delta`。多类型参数 `0ff6efc2` 和记录表 `6a619b02` 在 16:55:19、16:55:21 分别冻结。[独立输入生成器](oracle.py)于 16:55:37 在原写法上验过，`4fc5cf14` 公开详细题目与参考程序，之后才试迁移。两份[原始作答](answers/)和[结果](results.json)在 `f3639083` 留存。重跑不扩大独立样本数。

按原始版本复测时，将 `baseline`、`types`、`tables` 分别指向 `d45a5c3b`、`0ff6efc2`、`6a619b02` 构建的程序。上方的单程序命令在集成修订 `bb621646` 上得到相同报告。

```sh
python3 -B -m experiments.stage131hold "$types" --tables "$tables" --baseline "$baseline" >target/frozen131.json
diff -u experiments/stage131hold/results.json target/frozen131.json
```

[验收结论](../../docs/stage-131-hold.md)解释漏项、同型错接和校准使能多出的一个与门。
