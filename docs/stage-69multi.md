# 69　同一端口中的固定、复位后固定和动态位

在[三文件缓冲计数器](stage-64sta.md)上改变顶层参数、位宽和位序，旧任务对两种布局均报 `E_PORT: queued`，未交付部分结果。新任务分别按位识别 2 个和 3 个固定输出，保留 14 个动态端口位。**每种布局仍有 77 对动态起止点。** 将两位队列占用的输出位号还原后，12 份视图的所有时间值、端点和豁免均与 [64 的归档](../experiments/stage64sta/results.json)一致。

## 同一个零何时成立

[事前判据](../experiments/stage69multi/README.md) `7134e8ab` 固定两套位序。[试验顶层](../experiments/stage69multi/BufferedMeter.xum) `26a86c89` 显式引用原来的 [EventQueue](../examples/stage64/EventQueue.xum) 和 [Toggle](../examples/stage61/Toggle.xum)。两套布局都用同一份[逐端口预算](../experiments/stage69multi/budgets.xumt)。下表按**低位到高位**列出。q0、q1 为子实例中队列计数器的低位、高位。表中“初态”栏用通常的高位在左写法，x 表示未知。

| LAYOUT | queued 从位 0 开始 | spare 输入宽度 | 首事件 queued | 发送域复位沿后 |
| ---: | --- | ---: | --- | --- |
| 1 | marker、q0、q1、固定 1 | 2 | `1xxx` | `1000` |
| 2 | 固定 0、marker、固定 1、q0、q1 | 3 | `xx1x0` | `00100` |

`marker` 的同步复位值和下一状态都为零。Yosys 将它化为固定的零，Xumi 上电时该寄存器的值仍未知。按本工程启动协议，首次有效发送复位沿后才使用它的恒零证明。布局 2 的位 0 来自字面常量，从初始事件就已知。两个状态在网表上同为零。新报告保留不同的生效条件和寄存器来源。未使用的 `spare` 输入仍有时序预算。逐位检查 IR 使用和物理负载，两项都为零。

[解释回放](../experiments/stage69multi/__init__.py)用 [64 的独立事件日历和队列模型](../experiments/stage64flow/__init__.py)，逐事件改变保留输入。每个布局 13,052 个事件均按输出位值和已知掩码核对，覆盖全部四个占用数。两个域先后采样复位，第一项即可区分固定零和寄存器。这项验证使用 Xumi 解释器，未在布线器件上验证上电值。

## 如何验收和判错

[验收入口](../experiments/stage69multi/__main__.py) `46c07530` 显式传入并分别锁定 `ihp.sg13g2` 1.2.0、1.3.0。新包使用 10 ns 和 20 ns 理想主钟。检查实际 Q、D、时钟和同步复位，按[原方程](../experiments/stage64sta/endpoints.py)逐对比对 23 条输入到 D、42 条 Q 到 D、12 条 Q 到输出的连接。共 14 个触发器和 41 个组合单元。每个布局分别交付两种关系，逐组重建验证。

| 关系 | 每个布局每角实测 | 每个布局每角豁免 | 三角中最小建立裕量 | 三角中最小保持裕量 |
| --- | ---: | ---: | ---: | ---: |
| 相关 | 154 | 0 | +7.798390 ns | +0.137666 ns |
| 经审阅的异步 | 150 | 4 | +7.798390 ns | +0.137666 ns |

合计 1,824 项实测、24 项豁免，豁免只涉及两个方向进入首级同步器的建立和保持。每份 OpenSTA 原日志只允许一个未约束警告段，布局 1 为 `queued[0]`、`queued[3]`，布局 2 为 `queued[0]`、`queued[1]`、`queued[2]`。所有列出的位都有证明。时序模型不覆盖布线寄生、时钟树偏斜、亚稳性或复位协议的功能正确性。

[44 个故障](../experiments/stage69multi/faults.py)与[验收数据](../experiments/stage69multi/results.json) `aa9f7053` 分四组。

- 每个布局 8 次结构变更。固定高错接地、寄存器位变未知、一个动态位接地、动态位无驱动、删除一位、改变寄存器复位值或下一状态，均在包内被拒绝。另将两位动态输出互换，仍然可计时 77 对，独立工程判据发现两个 Q 的归属错了。
- 每份视图实际重跑一次被改动的 SDC，共 12 次。相关场景误切队列低位到高位，实测数降到 152。审阅场景将一条首级请求豁免换成同域队列路径，仍有 150 项。逐条核对发现漏测两项、多测两项。OpenSTA 均正常退出，核验报 `E_COVERAGE`。
- 各替换一个警告位，数量不变，12 次均报 `E_COVERAGE`。
- 在每次交付上改用另一参数值验证旧报告，4 次均报 `E_STALE`。

## 从仓库根复测

使用 Python 3.11+、Yosys 0.52、OpenSTA 2.0.17 和[固定三角库](stage-57.md)。只在可信的包与工程上运行。输出目录必须尚未创建。

```sh
python3 -m unittest discover -s experiments/stage69multi -t .
cargo build --locked --release --bin xumi
. target/p38/env.sh
work=$(mktemp -d)
python3 -m experiments.stage69multi --compiler target/release/xumi \
    --liberty "$XUMI_LIBERTY" --out "$work/multi" --compare
```

换候选时用 `--compiler` 指定实际二进制。每份新交付都保留该程序的版本和摘要。跨版本比较只允许这两项变化，两个包锁、映射、逐项观测、位序、轨迹和判错结果都要一致。
