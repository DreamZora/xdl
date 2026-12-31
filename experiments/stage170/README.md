# 在只有 Verilog 工具的目录复验收到的 RTL

[采样历史](capture.xum)把[公开的 Trial](../hdl_history/Trial.xum)固定在 13 位、三级、标志在低位。断言只对这组参数成立，写在持有该配置的模块中。[字节中继](relay.xum)串联两次[寄存器反序](reverse_byte.xum)，输出应原样延迟两拍。

从仓库根运行。生产者只用一个 `xumi`。交付前先审阅[随包测试台](capture_tb.v)，它由调用方独立提供，不从生成的 RTL 推导期望。

```sh
d=experiments/stage170
x=target/release/xumi
out=$(mktemp -d)
"$x" export "$d/capture.xum" --lib experiments/hdl_history/Trial.xum \
    --format sv --out "$out/history" --example "$d/capture_tb.v" \
    --require low_tag --require cleared --require held
"$x" export "$d/relay.xum" --lib "$d/reverse_byte.xum" \
    --format v --out "$out/relay" --example "$d/relay_tb.v" --require round_trip
```

把整个 `history` 或 `relay` 目录交给接收方。以 Icarus 12 为例，接收方在收到的目录中执行：

```sh
set -eu
sha256sum -c SHA256SUMS
sim=$(mktemp -d)
set -- -g2012 design.sv  # relay 改成 set -- -g2005 design.v
iverilog "$@" -tnull
iverilog "$@" -s tb -o "$sim/plain" example.v
vvp "$sim/plain"
iverilog "$@" -DXUMI_CHECK -s tb -o "$sim/observed" checks.v example.v
vvp "$sim/observed"
```

历史短例应出现 `PASS 12`，中继应出现 `PASS 260`。不要只看退出码。打开旁路监测后，每行 `CHECK` 给出从 1 开始的沿号和按接线顺序排列的三位值（触发、实际判定、失败）。采样点在上升沿前。定义 `SHORT` 只跑两拍，输出正确但没有断言判定机会，不能计为断言通过。完整判据见[预登记](plan.md)。

## 从两套解包程序复测

在仓库根运行，参数为普通程序和静态 ORC 程序。宿主使用 Python 3.10+ 标准库、Linux bubblewrap、Debian x86-64 布局的 Icarus 12（含 vvp、ivl 与各 VPI 模块）、Yosys 0.52（`synth -noabc`）、GNU sha256sum、ldd 和 readelf。

```sh
python3 -B -m experiments.stage170 "$x" --jit "$jit"
```

宿主给短例追加[历史日志](../hdl_history/__main__.py)的其余输入和独立预期，才将完整的测试台交给生成端。生成端无 Python，接收端仅挂载[原生工具和交付目录](downstream.py)，另为两级 RTLIL 放入各自的设计和同一测试台。按 257、260 拍分别核对 513、519 个采样点，额外从输入推导每拍哪些规则应有判定机会。逐条对比原生仿真与导出检查器的触发、实际判定、失败次数和首次失败所在沿。首个复位前没有引脚预期。注错后恢复原输入，重新对正确版本执行 `--check`。替换旧图时，接收方检测文件混用，生成端从原输入重新生成并逐项比对。校验表只用于完整性核对，不作为来源认证。
