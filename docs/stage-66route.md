# 66a　接收域历史存储的三次 HX1K 布线

[64e](stage-64ram.md) 的 256×16 历史存储可装入 HX1K-TQ144。三次布线中，nextpnr 报告的两条同域最慢路径均满足对应主钟周期。**六条路径都从逻辑单元到逻辑单元，没有经过 RAM 数据口。** 要判断 RAM 的时序覆盖，需另查[端口时序弧](../experiments/stage66arcs/README.md)和[逐对路径](../experiments/stage66paths/README.md)。[位流回放](../experiments/stage66replay/README.md)另验数字功能。

## 输入与核对

[事前判据](../experiments/stage66route/README.md)固定了器件、引脚和种子。[重建入口](../experiments/stage66route/__init__.py)沿用 64e 的三个 Xumi 文件和[时序预算](../experiments/stage64ram/budgets.xumt)。给 `xumi` 显式传入 `extensions/ice40/ram`，生成锁。工具宿主验锁后调用 `ice40.ram:map`，核对来源、IR、字级 RTLIL、原始网表和两份映射输出与 64e 一致。六项摘要见[归档](../experiments/stage66route/results.json)。

- 两个时钟分别约束到发送端口 `tx_clk` 的 10 ns 和接收端口 `rx_clk` 的 20 ns。只把这两条主钟意图写入 SDC。此处的频率不包括输入输出预算、复位窗口、保持、跨域关系或亚稳性分析。
- 每次由 nextpnr-ice40 0.9-3 的 heap 布局和 router1 布线。按 IceStorm TQ144 引脚表反查 [PCF](../experiments/stage66route/design.pcf) 规定的 65 个位置，并核对每一位的外部连接。52 脚接发送时钟，61 脚接接收时钟。这套试验分配没有对应的实板。
- 三次均使用 103 个 LC、65 个 I/O、3 个全局缓冲和 1 个 RAM。追踪两根时钟从管脚到全局缓冲的实际接线，发送和接收域各有 8、57 个上升沿寄存器。块位于 `X3/Y5/ram`，读写口同接接收域的全局时钟，均为 16 位模式。布线网表的 4096 个初始化位为 `x`，没有上电内容保证。

## 实测的同域最慢路径

从布线后 `report.json` 的两组上升沿路径逐段求和，核对网号、起止时钟和最大频率倒数。下表单位为 ps，裕量按主钟周期减路径延迟得到。未使用布局结束时的中间频率。

| 种子 | 发送延迟 | 发送裕量 | 接收延迟 | 接收裕量 |
| ---: | ---: | ---: | ---: | ---: |
| 41 | 4414 | 5586 | 3441 | 16559 |
| 42 | 4442 | 5558 | 4344 | 15656 |
| 43 | 4442 | 5558 | 3441 | 16559 |

在种子 41 下重新运行四次。前三个反例中 nextpnr 均返回成功。

| 改动 | 实际结果 | [核对方式](../experiments/stage66route/audit.py) |
| --- | --- | --- |
| 交换两个目标周期 | 发送 50 MHz，接收 100 MHz | 按各自的时钟网逐一比对 |
| 漏掉接收主钟 | 发送仍为 100 MHz，接收退回 12 MHz | 核对实际约束和加载日志。全局 `target_freq` 在正确布线中也为 12 MHz，不能用于推断各主钟目标 |
| 交换地址低两位的 42、80 脚 | 资源数和两个频率目标仍满足，两个物理位置错误 | 从原 PCF 和器件管脚库推导预期位置，检查实际 I/O 单元 |
| 发送周期缩短为 1 ns | 返回 1，发送裕量 −3414 ps，接收仍有 16559 ps | 保留失败报告，核对负裕量及报错时钟 |

## 从仓库根复测

```sh
python3 -m unittest discover -s experiments/stage66route -t .
cargo build --release --locked
. target/p38/env.sh
work=$(mktemp -d)
python3 -m experiments.stage66route --compiler target/release/xumi --out "$work" --compare
```

离线四项测试使用 Python 3.11+。实际重建需要 Yosys、nextpnr-ice40 与 IceStorm，引脚表和二进制器件库位于 `$XUMI_ICE_ROOT/share` 下。使用本地解包工具时由 bwrap 将该目录挂到工具的 `/usr/share`，只开放当前单次布线目录写入。省略 `--out` 时使用临时目录并在退出时清理。

输出根保留源码快照、`ram.lock`、`timing.json`、`map/` 和 `map-summary.json`。三组 `seed41` 至 `seed43`、四组反例各保留 `mapped.json`、`design.sdc`、`design.pcf`、`routed.json`、`report.json`、`design.asc`、`design.sdf` 与 `route.log`。本机 `receipt.json` 记录编译器及这些输入输出文件的原始摘要。

两次独立重建中，七组产物仅运行日志和对应收据有差异。`--compare` 核对归档中的映射摘要、器件库、三套布线文件、时钟路径及反例结果。网表和报告摘要只归一化 Yosys 安装前缀。编译器、包锁和日志的原始摘要随本次输出保留，不要求跨版本或运行耗时相同。
