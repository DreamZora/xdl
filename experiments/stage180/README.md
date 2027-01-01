# 一份层次 SV，两个不同宽度的接收实例

在仓库根从[顶层](relay.xum)、[子模块](delay_word.xum)和[独立接收端](relay_tb.sv)交付一个自检工程：

```sh
x=target/release/xumi
d=experiments/stage180
out=$(mktemp -d)
"$x" export "$d/relay.xum" --lib "$d/delay_word.xum" --format sv --parametric \
    --require pipeline --example "$d/relay_tb.sv" --out "$out/ip"
```

接收方只需交付目录和自己的 SV 工具。用 Icarus 12 执行：

```sh
cd "$out/ip"
sha256sum -c SHA256SUMS
iverilog -g2012 -s tb -o ../sim design.sv checks.sv example.sv
vvp ../sim
```

应看到一次未验证参数提示和 `PASS two instances`。接收方给 DUT 和对应的被动检查器传相同的 W；W=6 对应 8 位端口，W=127 对应 129 位端口。顶层把 W 加一传给子模块，子模块又加一决定实际字宽。两条独立输入在第二个业务沿后分别送出字节与第 129 位。第三个业务沿前才有两份历史可检查。综合只读 `design.sv` 和用户自己的接收逻辑。

## 复验

按[公开判据](plan.md)从仓库根使用普通版和相同修订的静态 ORC 版。Linux x86-64 运行器需要完整 Git 历史、Python 3.11+、bubblewrap、ldd、readelf、GNU sha256sum、Icarus 12 及 vvp、Yosys 0.52，沿用[第 170 阶段的 Debian 工具布局](../stage170/downstream.py)。`--out` 要求父目录存在且输出目录全新。

```sh
python3 -B -m experiments.stage180 --compiler "$x" --jit "$jit" --out "$RUNNER_TEMP/stage180"
```

- [生成端](__main__.py)在两个隔离空间分别实际导出并验包。每个引擎核对三档参数化输入的具体特化值和逐拍断言、未触发和旁路错误，拒绝非法参数和缺失规则，再篡改并恢复检查器与来源映射。省略 `--jit` 时仅复测普通程序，报告把 ORC 标为 `not_run`。
- [接收端](receiver.py)使用临时副本，只挂载 HDL 工具、交付文件和激励。比较三档、两档并存、关闭和打开监测、删除设计内断言及错误旁路。以原始输入日志计算期望，逐项核对原生与下游的观察和错误。具体特化还分别检查 V、SV、字级和门级 RTLIL 在通用综合前后的行为。
- 输出 `report.json` 记录实际工具和程序版本、母子宽度约束拒绝、各模式观察点、检查器的判定与失败次数、综合后的触发器位数及组合成本。该过程不评定器件时序。
