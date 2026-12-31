# 61　双时钟工程的事件交付验证

[EventMeter](../examples/stage61/EventMeter.xum) 把发送和接收端分别挂到上升沿时钟。子模块 [Toggle](../examples/stage61/Toggle.xum) 允许一个在途事件。两条 `sync_level` 链分别传递请求和确认。每次发送翻转请求位，直至对端实际握手并返回确认才允许下一次发送。父级两个三位计数器按各自本地沿前握手条件更新。共 12 位状态，其中 6 位计数，2 位握手，4 位同步。

**12,484 个事件中，发送端接受 134 次，接收端交付 134 次，确认完整返回 134 次。** 两个计数器各回绕 16 次，不能仅用最终计数判定无丢失。启动时，两侧必须先各自采样同步复位，首个事件仍为全未知。复位解除可分开进行。运行中只验证停发、排空、确认返回后同时清零两侧，不支持任意一侧独立复位时的事务恢复。

## 数字协议和静态时序分别核验

[独立判据](../experiments/stage61cdc/README.md) 和源例在 `4ee7a4a5` 固定。[参考状态机](../experiments/stage61cdc/__init__.py) 分开记录事件位置和许可返回，不读取内部翻转位。每个同时上升沿只推进一次沿前状态。两侧快慢关系覆盖 2∶5、5∶2、3∶7，另有逐步停钟与恢复。共 278 个同时上升沿，72 次接受和 54 次交付与另一侧非复位上升沿同时发生。忙时有 700 次请求，接收端有 27 个上升沿因反压未交付。

| 事件编号 | 观察点 |
| ---: | --- |
| 2、6 | 先发送端后接收端分别采样复位，另一端未复位时仍保留未知 |
| 10 | 发送第一项，`ready` 变低，随后接收端停钟 |
| 46、50 | 接收端恢复，第二个上升沿后 `pending` 才变高 |
| 54～70 | 发送端停钟，接收端持续反压，事件仍待交付 |
| 74 | 接收端交付一次，此后在发送端停钟期间没有重复交付 |
| 110、114、118 | 发送端恢复后，第二个上升沿后许可才返回，第三个上升沿接受下一项 |

[实测脚本](../experiments/stage61cdc/__main__.py) `1aa6a36c` 用相同输入核对解释器（每批 47 个事件）、Verilog、SystemVerilog、字级与位级 RTLIL 以及四种导出的 Yosys 通用综合网表。正常工程全程符合独立预期。另取显式包任务 `ihp.sg13g2:dual` 生成的 `mapped.v`，摘要前缀 `c146f2078b34`。对三个固定 Liberty 分别执行 Yosys `read_liberty` 提取可执行模型，在 Icarus 展开 12 个触发器和 29 个组合单元，逐事件均符合预期。三个角得到完全相同的逻辑函数，数字回放没有仿真工艺延迟或亚稳态。约束、例外和建立保持检查见[独立时序验收](stage-61.md)。

## 保留反例

[归档](../experiments/stage61cdc/results.json) `c12b0bb4` 记录每次单改。故障工程先把解释轨迹与独立预期比较，再核对四种导出及其通用综合网表是否逐事件重现相同错误。下表计数为发生输出差异的事件数，三次单改分别统计。故障未重复做工艺映射。

| 单改 | 首差 | 差异事件数 |
| --- | --- | ---: |
| 请求位为高时提前给出许可 | 第 10 个事件，`ready` 仍为 1 | 11,080 |
| 确认时忽略反压 | 第 54 个事件，`pending` 提前清零 | 12,424 |
| 只按待交付状态增加接收计数 | 第 54 个事件，`received` 提前加一 | 10,140 |

直接绕过前向同步链读取异域寄存器时，编译器报 `E_CDC`，不输出 RTLIL。这与上述三种合法但行为错误的工程分开统计。

## 从仓库根复测

按[三角准备步骤](../experiments/sta_probe/ihp/README.md#复现)设置 `XUMI_LIBERTY`。实测需要 Python 3.11+、Rust release、Icarus 12、Yosys 0.52、ABC 和 OpenSTA 2.0.17。使用受信任的显式包和模型。

```sh
python3 -m unittest discover -s experiments/stage61cdc -t .
cargo build --locked --release --bin xumi
d=$(mktemp -d)
pkg=extensions/ihp/sg13g2
target/release/xumi --extension "$pkg" --emit extension-lock -o "$d/lock.json"
python3 -m xumi_tools extensions --extension "$pkg" --locked "$d/lock.json" \
  --run ihp.sg13g2:dual -- examples/stage61/EventMeter.xum --lib examples/stage61/Toggle.xum \
  --timing examples/stage61/budgets.xumt --relation examples/stage61/reviewed.toml \
  --liberty "$XUMI_LIBERTY" --out "$d/sta"
python3 -m experiments.stage61cdc --compiler target/release/xumi --out "$d/replay" \
  --mapped "$d/sta/mapped.v" --liberty "$XUMI_LIBERTY" --compare
```

仅做逻辑回放时可以跳过包任务，同时去掉最后一条的 `--mapped`、`--liberty` 和 `--compare`。报告将目标回放标为 `not_run`。完整复测只允许替换编译器本身的摘要，其他工具、激励、导出和观测均须与归档一致。
