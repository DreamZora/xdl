# N2 · 完整 4×4 tiny-tpu 复测

[TinyTpu](../../../examples/tiny_tpu/TinyTpu.xum) 保留固定版本[上游](https://github.com/tinycomputers/tiny-tpu/tree/910063ac2019e1ac8646d64ad176afd2c22a5d91/rtl)的输入转置、权重驻留、送数、排空和结果寄存。七份 Xumi 均为手写。仓库保留[上游 MIT 许可](../../../examples/tiny_tpu/LICENSE.tiny-tpu)。[验收报告](../../../docs/stage-n2.md)区分上游、解释器和四份产物，并记录一次能通过 RTL 仿真却在综合时丢位的反例。

## 从仓库根复测

短测需要 Rust release 和 Python 3.10+。第一组计算以负单位阵左乘 1 至 16 排成的矩阵。34 个事件包含初始复位和第 0～15 拍，每拍先拉低时钟再上升。第 14 拍 `done` 拉高，第 15 拍 `C[3][3]` 才变为 −16。

```sh
cargo build --locked --release
python3 -m unittest discover -s experiments/tiny_tpu -t .
python3 -m experiments.tiny_tpu.full --compiler target/release/xumi --quick
```

查看四种输出及源码映射。每个命令只依赖同一份 Xumi 二进制。`netmap` 的文件名和摘要对应本次命令使用的路径。正式重放用[工程清单](project.py)复制七份文件后在同一个临时目录按基名编译。

```sh
(
    cd examples/tiny_tpu
    set -- TinyTpu.xum --lib Input4.xum --lib Controller4.xum --lib Array4.xum \
        --lib Result4.xum --lib Pe.xum --lib ../mac/Mul8.xum
    for fmt in sv v rtlil gates netmap; do
        ../../target/release/xumi "$@" --emit "$fmt" -o "../../target/TinyTpu.$fmt"
    done
)
```

## 全部对照

本地四种输出需 Icarus Verilog、vvp 与 Yosys。`--local` 运行四个部件、计算顶层与五个变异，跳过上游。`--jobs` 控制并行工程数，默认 1，每个工作目录独立。`--quick` 仅跑解释器的首个任务。

```sh
python3 -m experiments.tiny_tpu.full --compiler target/release/xumi \
    --local --jobs 4 --json target/n2-local.json
```

[上游重放](upstream.py)另需 Git、GNU Make、C++ 编译器和 Verilator。`TINY_TPU` 指向 [N0 对照的固定版本](../README.md#重放)，仅使用提交中的四份原始 RTL。这里直接运行 [SV 测试台](upstream.sv)。复测 N0 原始 13 项测试另需其 Python 3.12 环境。

```sh
python3 -m experiments.tiny_tpu.full --compiler target/release/xumi \
    --upstream "$TINY_TPU" --jobs 4 --json target/n2.json
```

[正式记录](../../../docs/measurements/n2.json)另含 Linux x86-64、LLVM 21 和 `llvm-config` 环境下的引擎边界测试。先验证同一构建能用 ORC 跑同步 Blink 的 5 个样本。TinyTpu 必须在 ORC 显式事件、ORC 隐式周期和解释器隐式周期三种调用下拒绝执行，均报 `E_TARGET`。

```sh
cargo build --release --locked --features llvm-orc --target-dir target/n2/orc
python3 -m experiments.tiny_tpu.full --compiler target/release/xumi \
    --upstream "$TINY_TPU" --orc target/n2/orc/release/xumi --jobs 4 --json target/n2.json
```

若单独复查[另一版 Verilator](../../../docs/measurements/n2-upstream.json)，将 `PATH`、`VERILATOR_ROOT` 切换为相应安装，再执行以下命令。仅工具版本字段应有差异。

```sh
python3 - <<'PY'
import json, os
from pathlib import Path
from experiments.tiny_tpu.full.oracle import vectors
from experiments.tiny_tpu.full.upstream import run_upstream
data = run_upstream(Path(os.environ["TINY_TPU"]), list(vectors()))
Path("target/n2-upstream.json").write_text(json.dumps(data, sort_keys=True, indent=2)+"\n")
PY
```

## 如何判错

- [整数预期](oracle.py)按相对拍号与行列坐标求每个 PE 的部分点积，使用 [N0 的独立结果](../oracle.py)核对 `done` 与整个矩阵。每次计算输入只在启动沿提供。端口使用非负十进制补码位型。矩阵元素从低位按行排列。
- [重放入口](__main__.py)先比对 N0 输入摘要，再核对全部 1,740 个事件。解释器和[硬件测试台](../replay.py)均拒绝轨迹缺失、额外记录或未知输出。SV 和 Verilog-2001 分别单独解析，RTLIL 用 Yosys 读回。四种产物都在 `synth -noabc` 前后用 Icarus 检查。
- [结构检查](hardware.py)逐个比对实例、邻居、边界、独热选择、触发器和端口位序。[映射检查](mapping.py)核对文件、产物、实例路径与寄存器更新位置。检查的是本次生成的产物，综合网表重新命名后的对象另由结构和行为验证。
- [故障实验](faults.py)只改动临时副本。第一次用原始预期检查解释器首错。第二次保持原输入，独立推导错误电路的全部输出，让解释器和八条硬件路径核对到最后一个事件。检查每个反例的内部首差与首次错误结果，编译失败不算检出。
- [编辑和恢复](EDITS.md)用同一份二进制单独测量。复查拼接位宽时，运行 `python3 -m experiments.stage5.check_extra --compiler target/release/xumi`。首个反例使用独立的 16 位组合电路。

## 规模与重放成本

[规模脚本](measure.py)需要 Linux 和 GNU time。默认按[正式验收记录](../../../docs/measurements/n2.json)核对源、输入、硬件和输出轨迹摘要，运行 11 轮。测新版本时，可用 `--reference target/n2.json` 指定同一版本完整验收产生的报告。连续编辑的计时与失效范围见[九步配对测量](EDITS.md#九步配对测量)。

```sh
python3 -m experiments.tiny_tpu.full.measure --compiler target/release/xumi --json target/n2-scale.json
python3 -m experiments.tiny_tpu.full.edits --compiler target/release/xumi --json target/n2-edits.json
```
