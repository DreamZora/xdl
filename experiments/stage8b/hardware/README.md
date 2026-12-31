# 8b.3　RAM 与同步 FIFO 的四种输出

## 从仓库根复测

需要 Python 3.10+、Icarus 的 `iverilog` 与 `vvp`、Yosys。命令行的 `--jobs` 默认值为 1，每个配置和输出格式都在独立临时目录运行。短测取 8 位、深度 3 的三种读模式和 FIFO，再加深度 1 的 FIFO，共 962 拍。短测和全测都重放全部八个故障。加 `--target sv`、`v`、`rtlil` 或 `gates` 可单独复测一种输出。

```sh
cargo build --locked --release
python3 -m unittest discover -s experiments/stage8b/hardware -t .
python3 -m experiments.stage8b.hardware --compiler target/release/xumi --quick
python3 -m experiments.stage8b.hardware --compiler target/release/xumi --jobs 4 --json target/8b-hardware.json
```

## 判据

[运行器](runner.py)核对 [8b.1 向量](../storage/README.md)的 SHA-256，包含配置顺序、输入、沿前和沿后全部端口值与已知掩码。只给独立的 Rust 编译器传 Xumi、参数与输出格式，编译时清空 `PATH`。每组都从同一源文件分别生成四种输出，原始与综合后各跑一次 [Icarus 测试台](../storage/rtl.py)。

- 双 RTL 分别单独用 `-g2012` 与 `-g2001` 检查方言，然后重放原文。Yosys 在 `proc; opt; memory_share; memory_collect; opt_clean` 后核对推断结果，让同一地址分开写的各位合并为一个带掩码的写口。
- 字级和门级用 `read_rtlil` 直接读回结构。用 `write_verilog -noattr` 导出给 Icarus，核对 Verilog-2001 解析。字级只许组合读，时钟读寄存器和同址新值选择在数组外。门级检查每个引脚和允许单元，存储阵列须有 `W × D` 个上升沿使能触发器，所有状态须连接到 `clk`。同步读寄存器或 FIFO 计数、指针另计。
- [结构检查](audit.py)要求双 RTL 与字级各保留一个 `$mem_v2`，核对宽度、深度、全 X 初值、单读、单写、写时钟极性与接线。综合另从检查前的设计开始，运行 `synth -flatten -noabc`，禁止组合环、剩余存储单元、锁存器与多位门引脚。报告保留综合前类别计数以及综合后总单元与触发器数。
- 比对时 X 位须逐位读出 X，Z 和 0 都不能替代。首次复位前只检查组合读，之后每拍检查沿前和沿后。对[八个源代码故障](../storage/README.md#双-rtl-结果)沿用原始向量，要求每条路径分别命中预期拍、相位、端口和精确位串。工具出错、漏拍、故障被优化掉或提前出现其他错误都会使验收失败。

单点镜像编辑的实验可复用 `synthesize(work, case, target, text, initial=...)`。按地址递增提供完整字序列，双 RTL 和字级核对 `INIT` 的每个字，门级按 `xumi$cells$行号` 取各字的 `init` 并核对覆盖的触发器输出。下面的 66 组仍然使用未初始化数组。

## 复测结果

Xumi 0.6.0、Python 3.14.4、Icarus 12.0、Yosys 0.52（fee39a328）下，四种输出在综合前后均通过。每条路径分别重放 45 组 RAM 的 5,391 拍和 21 组 FIFO 的 7,230 拍，检查 12,570 个沿前和 12,621 个沿后样本。RAM 沿后包含 75 个整字未知和 154 个部分未知样本。第三拍部分写同址时，旧字读出 `xxxxxxxx`，新字读出 `x1x1x1x1`。8 个故障各有 8 条路径，64 次都命中预期首差。

下表仅统计 66 个正确配置，产物字节为 Rust 原始输出之和。综合前，双 RTL 和字级的阵列全部保留一个读口与一个写口。门级的 3,172 个阵列触发器只统计 `$_DFFE_PP_`，不含阵列外的寄存器。

| 格式 | 产物字节 | 综合前阵列 | 综合后总单元 | 其中触发器 |
| --- | ---: | ---: | ---: | ---: |
| sv | 111,999 | 66 个 `$mem_v2` | 12,024 | 3,648 |
| v | 118,632 | 66 个 `$mem_v2` | 12,024 | 3,648 |
| rtlil | 444,672 | 66 个 `$mem_v2` | 12,072 | 3,648 |
| gates | 3,874,159 | 3,172 个触发器 | 12,054 | 3,597 |

`read_new_W8_D3` 的字级和门级直出分别有 16、160 个单元，综合后分别有 142、140 个单元，均含 32 个触发器。单元粒度和存储表示都会影响计数。此处未使用器件映射，不能据此推算芯片面积、块 RAM 占用或物理时序。

`fifo_W8_D3` 的数组、计数器和指针共 30 位。双 RTL 和字级的综合结果有 32 个触发器。Yosys 将读地址寄存器并入存储口，在展开时同时保留 2 位的 `head` 与 `$\cells$rdreg[0]$q`。直接门级综合后有 30 个触发器。深度 1 时，`head` 和 `tail` 化简为常量，四种输出都从 11 位状态降到 9 个触发器。复查可用下列命令，改变 `-P D=3` 为 `-P D=1` 对照。

```sh
target/release/xumi examples/storage/fifo.xum --emit rtlil -P W=8 -P D=3 > target/fifo.il
yosys -p 'read_rtlil target/fifo.il; hierarchy -check -top Fifo; synth -flatten -noabc -top Fifo; write_json target/fifo.json'
```

用 `a3907c7` 的 release 两次全测分别开 5、4 个任务，JSON 报告逐字节一致。各组的源码、产物摘要、综合前单元分类、综合后规模及故障首差都在 `designs` 中。以下摘要不包含构建路径、工具版本与二进制哈希，编译器输出文本或 Yosys 优化变化仍会影响结果。详细 JSON 留在 `target/`。

```sh
python3 - <<'PY'
import hashlib, json
with open("target/8b-hardware.json") as report:
    designs = json.load(report)["designs"]
data = json.dumps(designs, sort_keys=True, separators=(",", ":")).encode()
print(hashlib.sha256(data).hexdigest())
# affd6d79066ee52bbe076d3da2b14c4d25c2aa3a8a7f2d25b6128b54fc9ca1be
PY
```

## 第 39a 阶段的字级复查

原始导出与正式综合改为独立 Yosys 进程。默认仍然要求原始字级网表的状态数等于源级位数。只有明确使用 `experimental-rtlil-forwarding` 编译的试验程序才需在验收命令后加 `--rtlil-forwarding`。该选项为实际写成 `read_new` 的字级实例逐一核对六组同步寄存器、引脚、位宽和额外 3W+2 位状态。包括把旧值故意改成新值的源代码故障。原来的四态向量、预期首差和门级检查保持不变。
