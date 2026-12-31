# N3.1　高有效同步复位阵列

[生成器](__init__.py)将 [N2 的七份 Xumi](../full/README.md)放到独立目录。六个有状态的模块统一改成 `sync rising(clk) reset high(rst)`，复位引脚为 `rst: bit`。组合乘法器和[原 MIT 许可](../../../examples/tiny_tpu/LICENSE.tiny-tpu)逐字节复制。顶层仍叫 `TinyTpu`，矩阵顺序、调试口、实例名与源行保持原样。这里验证的是接入[分块工程](../../../docs/npu-plan.md#让整个系统算完一层)的 Xumi 扩展。上游复刻仍使用原低有效异步复位，见 [N2 验收](../../../docs/stage-n2.md)。

## 从仓库根复测

短测使用 Python 3.10+ 和默认 Rust release，重放 N2 与 N3.1 的完整解释器输入。单测也会离线重算输入和源码摘要。

```sh
cargo build --release --locked
python3 -m unittest discover -s experiments/tiny_tpu/sync -t .
python3 -m experiments.tiny_tpu.sync --quick
```

全测增加 Icarus、vvp 和 Yosys。默认一次验证一个格式，`--jobs` 可指定并行数。可选的 `--orc` 另需[带 LLVM 21 的构建](../../stage7d/README.md#7d3-进程内-orc)，专门检查超宽值拒绝。省略时跳过该项。

```sh
cargo build --release --locked --features llvm-orc --target-dir target/orc
python3 -m experiments.tiny_tpu.sync --jobs 2 --orc target/orc/release/xumi --json target/n3-sync.json
diff -u experiments/tiny_tpu/sync/results.json target/n3-sync.json
```

生成单独源目录可使用下列调用。重复运行可复用相同内容，遇到同名不同内容会报错。返回值的首个路径是顶层文件，其余六项分别传给 `--lib`。

```sh
python3 - <<'PY'
from pathlib import Path
from experiments.tiny_tpu.sync import materialize
print(*materialize(Path("target/n3-sync-src")), sep="\n")
PY
```

## 判据与实测

- [事件预期](oracle.py)沿用 N2 的 55 次启动、870 个上升沿、54 个完成脉冲和 53 个完整结果。参考按坐标计算部分和与结果。每拍核对全部 16 个处理单元的权重、激活和部分和，以及阵列边界、控制状态、完成和结果。启动后第 14 拍 `done` 拉高，第 15 拍末项更新。首块的末项在这两拍依次为 0、−16。
- [解释器](runner.py)复测原 N2 共 1,740 个事件。另在首块装载时插入无时钟沿的复位，把保持旧状态作为错误预期。原 N2 在事件 11 的 `dbg_fsm_state` 从 1 清到 0，精确命中首差。
- 同步扩展在装载、送数、完成时各插入一次没有上升沿的完整复位脉冲，状态和输出均保持。原有两次中断分别发生在装载中与末项更新前，同时请求启动。核对沿前原值、复位沿清空、下一拍重新启动。显式事件共 1,746 个，首个低电平逐口查未知。隐式单步另验 870 拍及其沿前、沿后输出。显式选择 ORC 在首拍前报 `E_TARGET`，当前上限 128 位，阵列有 512 位向量。
- [硬件回放](hardware.py)跳过首个复位沿之前的未定义值。四种输出各在综合前后检查 1,745 个事件，包含三次沿间脉冲。双 RTL 先单独按目标方言解析，再检查复位选择器。两种直出用 Yosys 读回，检查复位引脚和值。各路径另查层次、各级时钟和复位、权重列初值及相邻单元接线。综合使用 `synth -top TinyTpu -noabc`，允许综合器将计数器清零条件合入同步复位。

[归档](results.json)使用 Xumi 0.6.0、Yosys 0.52、Icarus 12.0。七份 Xumi 合计 334 行，输入与输出摘要逐份记录。两次全测使用 3 和 2 个并行任务，报告相同。复测环境改变时需分别检查工具、程序摘要、产物与行为。状态共 1,551 位，综合后控制状态的最高位化简为常量，保留 1,550 位。下表按实例展开统计原语，综合前不同格式的单元粒度不同。这里未做器件映射或 STA。

| 输出 | 字节 | 综合前单元 | 综合后单元 |
| --- | ---: | ---: | ---: |
| SystemVerilog | 23,136 | 709 | 12,643 |
| Verilog-2001 | 30,622 | 689 | 12,643 |
| 字级 RTLIL | 100,735 | 617 | 12,643 |
| 通用门级 | 754,686 | 17,084 | 8,481 |
