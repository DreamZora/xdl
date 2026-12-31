# 四语言公共引脚注错

在 [Trial 公共接口](README.md) 上改接输入，保持[参考模型](spec.py)和沿前、沿后预期不变。每项先用原输入跑完，再注错，最后恢复原输入跑完。三次使用同一份 Icarus 仿真程序。Xumi、Chisel、SpinalHDL、Veryl 各 11 项的首差一致，均在 RTL 仿真检出。这里检验的是公共判据，不是各语言对内部源码错误的诊断能力。

步号从 0 开始，数值是十进制位串。纯组合矩阵的 `pre` 是换输入后第一次稳定采样。若同时错多个端口，按[测试台](check.py)的检查顺序报告第一个。

| 设计 | 引脚改接 | 首差步、相位与信号 | 预期 → 实测 |
| --- | --- | --- | --- |
| fifo2 | 满槽同时弹出、写入的第 6 步漏送 `vi` | 8 post.dout | 49148 → 100027 |
| arb1 | `ro` 接常 1，受阻时仍轮转 | 2 pre.grant | 2 → 1 |
| arb1 | 交换 `req[0]` 与 `req[1]` | 1 pre.grant | 2 → 1 |
| mac1 | 通过 `bias` 等效注入 `xa` 零扩展 | 7 post.dout | 16 → 2032 |
| mac1 | `vi` 比数据晚一个使能沿 | 2 post.vo | 1 → 0 |
| cdc | 第 30 步接收方就绪，桥的 `ro` 却为 0 | 30 post.vo | 0 → 1 |
| array1 | B 按列优先接入行优先接口 | 1 pre.total | 1 → 0 |
| array1 | 越界列号接到第 0 列 | 35 pre.picked | 0 → 1618274 |
| array1 | B 的末项 `B[1,4]` 接零 | 9 pre.total | 268435456 → 0 |
| bus1 | `addr[7]` 接零，地址 192 命中 64 | 211 pre.err | 1 → 0 |
| bus1 | 交换 `wr` 和 `allow` | 1 pre.ack | 0 → 1 |

- **乘加。** 对负的 9 位 `xa`，零扩展比符号扩展多 512。因此给 `bias` 加 `512 × signed(xb)`，按 19 位回绕。输出只取加法结果的第 14 至 4 位，回绕不改变这些位。第 1 步已改动输入，但前五组 `xb=-256` 的差值都被截掉；第 6 步换成 `-1`，两级流水后第 7 步首次可见。
- **跨域。** 首差表示事件仍有效。另用 `receiver.sv` 重放第 0 至 40 步，在沿前按实际握手计数：源侧只在第 16 步接受一次，桥外的接收方在第 30 和 40 步各收到一次。这里注入的是反馈丢失，不是绕过同步级。

## 复测

从仓库根运行，参数换成要检查的单语言 `.sv` 目录。需 Python 3.10+、`iverilog` 和 `vvp`。

```sh
python3 - target/stage94/xumi/out <<'PY'
import json, sys, tempfile
from pathlib import Path
from experiments.stage94.faults import faults

work = Path(tempfile.mkdtemp(dir="target", prefix="faults-"))
print(work)
print(json.dumps(faults(work, Path(sys.argv[1])), indent=2))
PY
```

[注错脚本](faults.py)记录首次改变的输入、首差、实例以及测试台 `$fatal` 的行列。仅当 `vvp` 返回 1 且测试台报出的步号、相位、端口和两侧值全部符合预期时，才计为检出。超时、编译失败、崩溃和未报错均不能通过。每个故障目录下的 `stim.hex` 是还原后的输入，`fault.hex` 和 `fault.log` 保留故障输入与首差。
