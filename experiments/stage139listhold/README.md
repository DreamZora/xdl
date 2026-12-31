# 从六路采集中取出四路

在默认参数下，每路输入占六位。先复位，再令第 4 路最低位置 1，最后停采：三拍应读到 0、1、1。从仓库根运行，只需本次构建的程序。

```sh
d=experiments/stage139listhold
target/release/xumi "$d/migrated/loom.xum" --lib "$d/slot.xum" --sim - <<'JSON'
{"inputs":{"rst":1,"load":63,"raw":1},"expect":{"frame":0}}
{"inputs":{"rst":0,"load":63,"raw":16777216},"expect":{"frame":1}}
{"inputs":{"rst":0,"load":0,"raw":0},"expect":{"frame":1}}
JSON
```

[原写法](original/loom.xum)直接列出物理编号。对照[两排拼接和筛选](migrated/loom.xum)的 `ACTIVE` 如何决定每个实例的名字、取样位置与使能。两种写法沿用同一个 [slot](slot.xum)。

## 重放保留工程与独立首稿

宿主验收依赖 Python 3.11+、Linux x86-64、bubblewrap、Yosys 0.52、Icarus Verilog 12.0 与 vvp。Python 从[独立接线表](oracle.py)生成激励与期望。使用传入的同一个程序编译两种写法。原始记录使用 `53dedf49`。

```sh
python3 -B -m experiments.stage139listhold target/release/xumi >target/hold139lists.json
diff -u experiments/stage139listhold/results.json target/hold139lists.json
```

- 解释执行检查所有输入。采集项目比较重复请求、故障、撤销与新进程结果；另在无 Python、无仓库的隔离进程中拒绝错误掩码，恢复后比对导出与轨迹。
- Verilog 和 SystemVerilog 分别按原方言独立解析，直接输出的两级 RTLIL 经 Yosys 转回 Verilog。四种输出均回放综合前和 `synth -flatten -noabc` 后的电路。
- [判据](plan.md)与[独立题面](edit/task.md)先于冻结。保留[首稿与修正](answers/)，隐藏验收不增加作答样本。两份答案自低位起的正确线号均为 8、10、11、2、3、6；脚本另做区间平移与改掩码，核对选线随之变化。
- [报告](results.json)在断言两种写法的路径和开销相同后合并显示，`cost_each` 是四种输出每一种的成本。[结果解读](../../docs/stage-139-lists-hold.md)另列两次修正与适用范围。
