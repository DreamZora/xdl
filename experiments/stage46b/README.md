# 46b · 编解码与位操作试用库

## 事前约定

采用普通 Xumi 和逻辑键 `std.coding`，无专用核心语义、生成插件或外部依赖。新接口只接受正整数参数，均无时钟、状态、额外周期或副作用。已知输入按组合逻辑取值。验证后仍按[标准库计划](../../docs/stdlib-plan.md)试用。

- 二进制与格雷码分别转换。单独检验两种方向，不以往返成功代替独立预期。编码本身不保证跨时钟安全。
- 从下标生成独热字，对越界下标返回全零和无效。从独热字编码下标，仅恰有一位有效时才返回该下标，空字或多选时返回零。多选另有标记。最低优先选择已有 `std.bits.XFirstOne`。
- 从 N 个 W 位紧排字选一个，零号在最低位，越界返回零和无效。另查置位总数、首尾连续零位数、全有、任有和奇校验。全零的两种零计数均为输入位宽。
- 对现有语法没有静态循环或通用移位的部分，以可检查的参数上界限定组合网络。覆盖一位、非二次幂、最大合法实例、非法参数、缺失导入和私有成员误用。对大位宽实际检查最高位和全宽进位。单列未知位边界。
- 保留[RV32 字节通路](../../examples/rv32/Lane32.xum)和[CORDIC](../../examples/dsp/Cordic.xum)作为两种用途的独立原写法。各换入下标译码和数据选择，沿用各自独立的引脚判据，并在试验副本中引入故障。核对解释器、双 RTL 与两种直接网表综合前后、来源、状态量和组合代价。逐项说明未覆盖范围。

## 在工程中使用

```xumi
import std.coding as C

module Select[N: pos = 4, W: pos = 8](
    in words: uint[N * W], in index: uint[bits(N - 1)],
    out data_out: uint[W], out valid: bit
) {
    inst pick = C.XMux[N = N, W = W](words = words, index = index)
    drive data_out = pick.data_out
    drive valid = pick.valid
}
```

仓库根运行。前三路从低位到高位依次是 0x11、0x22、0x33。下标 3 在两位地址内但超出三路选择范围。

```sh
target/release/xumi experiments/stage46b/Select.xum --library std.coding=stdlib/std/coding.xum \
    -P N=3 --sim experiments/stage46b/select.jsonl
```

## 完整复测

从仓库根使用 Python 3.11+、已有 Xumi、Yosys 0.52、Icarus 12.0。双引擎对照可用另建的 LLVM 21 版。归档取第 40 阶段的默认和 ORC 组合程序，组合程序只用于解释器以外的 JIT 回放。更换工具后先去掉 `--compare`，分开核对程序摘要。无 ORC 时去掉 `--orc`，只查软件路径加 `--quick`，两者都不能计作全量通过。

```sh
python3 -m unittest discover -s experiments/stage46b -t .
python3 -m experiments.stage46b --compiler target/release/xumi --orc "$jit" \
    --jobs 6 --json target/coding.json --compare
python3 -m experiments.stage46b.cost --compiler target/release/xumi --compare > target/coding-cost.json
```

[接口、结果和限制](../../docs/stage-46b.md)单列组合代价、宽端口与未知位覆盖。四格式均由 Xumi 直接导出，两份 RTLIL 通过 Yosys 转写 Verilog 后交给 Icarus。独立组件资源试验在实际输出中将对应特化指定为综合顶层。不把多个组件共享的逻辑分摊到单个组件。

如需重跑[首轮](prior.json) 16 路 65 位的全部 1,056 项，可在上面的双引擎环境另跑下列命令。该例映射网表用 Icarus 重放较慢。首轮与发布的试用库只改了未实例化的独热编码器，因此含全库源码摘要的映射文件会变，实际选择器输出、激励、资源和结果应相同。

```sh
python3 - "$jit" <<'PY'
from pathlib import Path
import json, sys
from experiments.stage46b import select
from experiments.stage46b.runner import execute
case = select(16, 65, wide=True)
got = execute(Path("target/release/xumi").resolve(), Path(sys.argv[1]).resolve(), case, "group", False)
old = json.loads(Path("experiments/stage46b/prior.json").read_text())["cases"][case.key+"/group"]
if any(got[k] != old[k] for k in old if k != "netmap"):
    raise ValueError("wide replay mismatch")
print("passed", got["samples"])
PY
```
