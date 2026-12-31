# 选择与独热译码第二轮

沿用[四轮判据](../stage80select/README.md#后三轮的进入条件)与[第一轮参数化试验](../stage80select/library/README.md)。本轮只考察两个公开工程，保留工程和独立修改另行验收。工程仍决定字节策略、输入接受与输出时机。两项零拍组合组件不提供对齐、掩码合并、仲裁或反压。

## 实跑前固定的对照

- 每个工程保留七版。显式版取 [Lane32](../../examples/rv32/Lane32.xum) 和 [Cordic](../../examples/dsp/Cordic.xum)。原库取 RC2 静态实包的 `std.coding`。试验库取同版原库和 [checked 副本](../stage80select/library/checked/)，将私有模块替换为[先算越界再取反](../stage80select/library/dual/IndexValid.xum)。两种库都分仅换选择、仅换译码、联用。只在临时目录用 [46b](../stage46b/) 既有的相应片段替换，联用原库时必须与 46b 工程逐字节相同。试验库仅换导入键。
- Lane32 仅换选择时两路半字 (2,16) 和四路字节 (4,8) 同时改用 XMux。仅换译码时以四路 XOneHotDecode 形成单字节写使能，半字、整字、非法访问继续走原逻辑。用[小端字节串判据](../rv32/parts/oracle.py)核对 320 组输入的对齐、读值、写使能和写数据。
- Cordic 用四个 (4,24) 选择器按列查询角度，第五个按行取值。四路译码仅选择象限对应的初始向量。用[独立角度和状态模型](../baselines/cordic.py)核对 5,245 拍，逐项检查沿前和沿后状态、16 步旋转、忙时保持待发请求、复位中止与最终结果。第一次复位前状态未定义，不要求二态输出。没有额外的旋转暂停或输出反压端口。
- 在试验库的单项与联用版各注入下列故障。必须能通过编译，并在两引擎、四种输出综合前后命中预期的首次错值。撤销后须恢复原映射和四份输出摘要，重跑两引擎与硬件。替换期间旧映射必须拒绝。锁与冷热切换用独立小工程检查。

| 工程 | 故障 | 沿后首差，从 1 起 | 预期 → 错值 |
| --- | --- | --- | --- |
| Lane32 | 字节下标低位反转 | 2 load | 1 → 0 |
| Lane32 | 半字下标反转 | 22 load | 1 → 0 |
| Lane32 | 单字节使能下标低位反转 | 1 byte_en | 1 → 2 |
| Cordic | 第零行列下标低位反转 | 3 dbg_z | 14,680,064 → 15,539,195 |
| Cordic | 行下标低位反转 | 3 dbg_z | 14,680,064 → 16,610,547 |
| Cordic | 第四象限起始符号接反 | 19 dbg_y | 3,557,553 → 636,751 |

静态解释器与同修订 ORC 独立核对全部已知输入。逐项核对实际实例、来源、参数、全图最大位宽、端口和状态。SV、Verilog、字级及直接门级 RTLIL 各以 Yosys `synth -flatten -noabc` 综合，分别在综合前后由 Icarus 回放。RTLIL 综合前用 Yosys 转写。Lane32 须无状态，Cordic 须保持 74 位。漏项、错算、静默切换、不可恢复或增加状态阻断对应项。逐格式报告组合单元与最长组合级数，单项和联用分别与原工程对比，试验库另与原库同写法对比。保留退化，不据此推断器件时序或编辑效率。

两个工程均采用二次幂路数，不消费 valid，本轮不证明有效位精度改善。另见[三值判据](../stage80select/README.md)。相同输入的重复执行不增加独立样本数。

## 从仓库根复测

用 [RC2 双构建](../stage83build/README.md)的已解包静态程序及同一修订的可选 ORC。环境同[第一轮](../stage80select/README.md#从仓库根复核)。需要 Python 3.14、LLVM 21、Yosys 0.52、Icarus 12.0。默认串行执行，`--jobs 4` 可并发回放同一设计的四种格式。加 `--quick` 只做软件、导出和映射核验，此时不比较全量归档。

```sh
set -eu
build=target/p83build/one
python3 -m experiments.stage80second --compiler "$build/dist/kit/xdl" \
    --orc "$build/jit/release/xdl" --out target/stage80second.json --jobs 4
cmp target/stage80second.json experiments/stage80second/results.json
python3 -m unittest discover -s experiments/stage80second -t .
```

最后一条命令离线复算输入、首差、工程来源并核对资源，包含[旧锁迁移](locks/README.md)的归档检查。迁移实跑另需 RC1。两组工程及两种使用 valid 的小工程分别记录。

[主记录](results.json)中的 `std` 使用原库，`dual` 使用试验库。`baseline` 是相应写法无错时的结果。每项 `faulty` 为注错后实测，`recovery` 是恢复后再次执行同一套核验所得的报告摘要，必须与 `baseline` 一致。`files` 是源码相对路径到 SHA-256 的整表摘要。`outputs` 分列四份实际产物。只有综合前后两次引脚核对都成功，才会保存相应 `cost`。故障组只运行至首错，资源比较仅使用正常组。
