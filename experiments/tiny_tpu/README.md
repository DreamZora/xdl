# N0 · tiny-tpu 参考环境

[加速器计划](../../docs/npu-plan.md)的 N0 在 Verilator 5.048 下通过。复核对象为 [tinycomputers/tiny-tpu](https://github.com/tinycomputers/tiny-tpu/tree/910063ac2019e1ac8646d64ad176afd2c22a5d91) 的物理 4×4、权重驻留、有符号 INT8 乘数与 INT32 部分和。按[上游 MIT 许可](https://github.com/tinycomputers/tiny-tpu/blob/910063ac2019e1ac8646d64ad176afd2c22a5d91/LICENSE)保留来源。本组保存独立测试和[结果摘要](../../docs/measurements/tiny-tpu-n0.json)，运行时读取本地指定修订的原始文件。

## 重放

单测用 Python 3.10+ 标准库。从 Xumi 仓库根运行。

```sh
python3 -m unittest discover -s experiments/tiny_tpu -t .
```

完整验收需要 Git、GNU Make、C++ 编译器、Verilator 和独立 Python 环境。按[上游 CI](https://github.com/tinycomputers/tiny-tpu/blob/910063ac2019e1ac8646d64ad176afd2c22a5d91/.github/workflows/rtl.yml)使用 Python 3.12。上游固定 Verilator 5.036，本次使用 5.048、G++ 15.2.0 和 Python 3.12.13。确保 `verilator`、`cocotb-config` 和 `python` 均来自预期环境。以下是从空目录准备副本并重放的一种方式。

```sh
set -e
work=$(mktemp -d)
export TINY_TPU="$PWD/.worktrees/upstream/tiny-tpu-910063ac"
git clone --no-checkout https://github.com/tinycomputers/tiny-tpu.git "$TINY_TPU"
git -C "$TINY_TPU" checkout --detach 910063ac2019e1ac8646d64ad176afd2c22a5d91
python3.12 -m venv "$work/env"
. "$work/env/bin/activate"
python -m pip install cocotb==2.0.1 numpy==2.5.5 pytest==9.2.0
mkdir -p target
python -m experiments.tiny_tpu "$TINY_TPU" --json target/tiny-tpu-n0.json
```

入口[检查修订并复制已提交的文件](__main__.py)到全新临时目录，运行上游 Makefile、Python 测试及本地重放，成功后写 JSON。用户在上游工作树的未提交修改不参与运行。各层单独构建，检查实际执行的测试名、数量和状态。缺项、跳过、超时、额外用例、仿真错误、轨迹截断和未知值均阻止验收。默认保留原始工具错误的末段。结果文件记录所用输入、测试台和轨迹的 SHA-256、版本、参数、随机种子及首错。更换环境时先比较版本和测试清单，再对比轨迹。

## 结果和判据

| 路径 | 本次实测 |
| --- | --- |
| 未改动的上游测试 | RTL lint 通过。NumPy 黄金模型 5 项，cocotb 处理单元 2 项、阵列 3 项、顶层 3 项全部通过 |
| 独立模型 | 自写 Python 整数循环与上游 NumPy 函数对相同的 55 对输入逐项相符。上游矩阵用例种子 42，本地随机输入和 cocotb 运行种子 20260701 |
| 展平端口重放 | 53 次完整计算，2 次主动中断。共 870 个上升沿和 3 次沿间异步复位观察，每次检查 `done` 与 16 个结果。873 项全部相符 |
| 破坏符号位 | 清除 `A[0][0]` 的最高位，负单位阵首个结果在第 9 拍从预期 −1 变为 127 |
| 延迟末结果 | 让观察端看到上一拍的末元素，第 15 拍 `C[3][3]` 首次不符，期望 −16，实际 0 |

[整数模型](oracle.py)以采到 `start` 的上升沿为第 0 拍。此后立刻改变输入，验证内部锁存。每次计算含 4 拍装载、4 级传递和结果寄存，第 `9+r+c` 拍可见新元素，此前保留上次结果。第 14 拍 `done` 拉高，第 15 拍整块有效。分别在装载中和末结果锁存前于沿间断言复位，检查无需等待下个时钟沿就清除状态，随后重启。

[适配层](flat.sv)只接线。第 `[r][c]` 个 W 位元素放在低位起第 `(4*r+c)*W` 位。Python 单测遍历 128 位输入和 512 位输出的单热点。实际仿真另用所有 16 个位置的单热点负数分别左乘和右乘单位阵。[测试台](replay.v)按 Verilog-2001 向量读写，原始 RTL 和数组适配层按 SystemVerilog 编译。两个故障均由测试台注入，仍需完整接收轨迹并准确匹配首错。

## 版本与未覆盖项

另用 Verilator 5.032 单独运行本地展平重放，正常和两组故障的轨迹摘要均与 5.048 一致。该版本未跑 cocotb 2.0.1。Icarus 12.0 读取同一激励时，首个任务第 9 拍 `C[0][0]` 即为未知，复现了[上游预检](../../docs/npu-preflight.md)的端口问题。该路径失败，不能用二态仿真的结果替代四态结论。可在上述环境中切换到这两个版本后运行以下专项。

```sh
python - <<'PY'
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from experiments.tiny_tpu.__main__ import HERE, RTL, compare, replay, run, snapshot, trace

with TemporaryDirectory() as tmp:
    root = Path(tmp)
    snapshot(Path(os.environ["TINY_TPU"]), root)
    print(replay(root))
    print(run(root, "iverilog", "-g2012", "-s", "replay", "-o", "iv",
              *("rtl/" + name for name in RTL), HERE / "flat.sv", HERE / "replay.v"))
    samples = list(trace())
    print(run(root, "vvp", "iv", f"+count={len(samples)}"))
    print(compare(samples, (root / "trace.txt").read_text().splitlines()))
PY
```

该专项在 Icarus 的未知值处应以非零状态退出。N0 只签收上游参考环境和测试合同。[N1b.2 的单个 PE 和两种相邻连接](pe/README.md)已另行核对 Xumi、两种 RTL 与两种网表。[N2](full/README.md) 已复用本组 55 次启动验收完整阵列，额外核对每个处理单元的调试口。
