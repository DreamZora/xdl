# 在实际掩码上核对计数、优先编号和补码幅度

试用组件冻结于 `c11cb008`，库根为本目录的 [lib](lib/trial/)。只需 `xumi` 即可重放下列三组。第 1、2 组都返回编号 0，只有第 2 组有效。第 3 组的输入同时解释为补码 −128，绝对值 128 保留在八位无符号输出。

```sh
d=experiments/stage122
target/release/xumi "$d/monitor.xum" --library-root "$d/lib" --sim - <<'JSON'
{"inputs":{"data_in":0},"expect":{"count":0,"index":0,"valid":0,"magnitude":0,"negative":0}}
{"inputs":{"data_in":9},"expect":{"count":2,"index":0,"valid":1,"magnitude":9,"negative":0}}
{"inputs":{"data_in":128},"expect":{"count":1,"index":7,"valid":1,"magnitude":128,"negative":1}}
JSON
```

[调用例](monitor.xum)检查同一位型的三种解读；工程中有独立的有符号输入时，像 [probe](edits/probe.xum) 一样直接接入 `magnitude`。不要把希望保持非负的数直接 `as_sint`。三个模块均为组合逻辑，默认 W=8，验证范围 W=1…8、17、64、65、129。改变 W 只要满足正整数与工具容量，未覆盖时给出提示。

## 复测

在仓库根运行。公开结果用基线 `90e451d3` 的 release 程序，需 Python 3.11+、Icarus 12.0、Yosys 0.52。编译命令、注错方式及所有输出的检查见[回放器](./__main__.py)。

```sh
cargo build --release --locked --bin xumi
python3 -m experiments.stage122 --compiler target/release/xumi > target/components122.json
cmp experiments/stage122/results.json target/components122.json
```

加 `--standard stdlib` 时只切换候选库与导入键，保留[旧实现](previous/monitor.xum)的两个显式试用根。其余测试分别见[两个调用者](apps/README.md)、[编辑与恢复](edits/README.md)和[独立迁移及配对修改](hold/README.md)。组件的硬件取舍和适用边界见[第 122 阶段](../../docs/stage-122.md)。

每个输入按所有二态补全计算各输出位的共识。先用[复位前的寄存器](cold.xum)逐位引入未知值，在解释器中取 `--known-bits`。然后把同一输入送入双 RTL 和两级 RTLIL，在综合前后分别核对每一位。RTLIL 先通过 Yosys 转为 Verilog。已知输入必须逐位相同；未知输入不允许产生与参考相反的确定位，也不允许把参考无法确定的位强行确定。对能由补全确定、硬件仍输出 X 的位，分别累计 `conservative_bits`；`valid` 和 `negative` 不允许丢失这样的位。

[归档](results.json)的 `whole` 是联合顶层的成本，`separate_sv` 是只将一项输出组接到外部后重新综合的成本，不把多个独立综合的数字相加。复杂电路会共享或消去逻辑，器件结果不能由这两个量直接推断。
