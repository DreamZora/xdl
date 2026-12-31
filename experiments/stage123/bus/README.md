# 从同一份寄存器表接入两种总线

[面板](../panel.toml)只有一份。把 [APB 调用方](apb_panel.xum)接在主机上，或通过[带观测引脚的 AXI4-Lite 调用方](axi_panel.xum)接入[单槽桥](../../stage97/protocols/axi_lite/apb_bridge.xum)。两种接法都用生成的 `panel.xum`，不从协议适配器复制地址或实现读写副作用。

从仓库根编译，以新目录保存生成结果。可用 `--emit sv` 替代下面的 `--emit signature` 查看 RTL。

```sh
set -eu
p=experiments/stage97/protocols
b=experiments/stage123/bus
d=$(mktemp -d)
python3 -m xumi_tools.regmap experiments/stage123/panel.toml --out "$d/generated"
target/release/xumi "$b/apb_panel.xum" --lib "$d/generated/panel.xum" \
  --library-root "$b/lib" --library-root "$p/apb/lib" --emit signature
target/release/xumi "$b/axi_panel.xum" --lib "$d/generated/panel.xum" \
  --lib "$b/apb_panel.xum" --lib "$p/axi_lite/apb_bridge.xum" \
  --library-root "$b/lib" --library-root "$p/apb/lib" \
  --library-root "$p/axi_lite/lib" --emit signature
```

## 每次完成时才更新一次

- [`io.regmap.apb_port`](lib/io/apb_port.xum) 是显式试用库。它转发 32 位本地字节地址、数据、写方向和四位字节选择。准备阶段不发请求。访问阶段保持 `req`，由寄存器组用 `req & ready` 产生 `ack`。适配器用 [`io.apb.endpoint`](../../stage97/protocols/apb/lib/io/endpoint.xum) 返回应答；本例未完成时 `pready=0`，无效数据归零。无额外状态，不允许将 `ready` 组合接回 `ack`。
- AXI 桥采集 AW、W 和 AR 后才授权，串行访问同一 APB 目标。读数据在 APB 完成沿前取得，R/B 背压不会重做读清或写入。等待期间硬件仍可置位；清除和硬件置位同沿时保留新事件。同步高复位优先，取消尚未完成的请求，包括已经收了 W 却没收到 AW 的半写。
- 单时钟，按 32 位对齐访问；高位地址不截断。非法地址及写只读、写读清返回错误，桥回送 SLVERR。PPROT 不参与权限判定。只覆盖此单拍协议子集，不含突发、多 ID、跨时钟或板级时序。

## 复测及原始结果

需要 Python 3.11+、Yosys、Icarus 和 vvp。使用开发基线 `90e451d3` 的默认 release。按上面的命令准备 `d` 后从根执行：

```sh
python3 -m experiments.stage123.bus --compiler target/release/xumi > "$d/results.json"
diff -u experiments/stage123/bus/results.json "$d/results.json"
```

[独立参考](oracle.py)不读取生成器或表格，用每个字节和每个接收沿计算应答、寄存器和清除结果。检查真实输入与所有可见沿前、沿后引脚，另从解释器回包单独统计协议事件。每路都先验证漏传 APB 库根会拒绝编译，再核对生成模块来源。每种格式单独执行综合前后回放。

| [实测](results.json) | 拍数 | APB 完成读 / 写（含错误） | 错误 / 等待拍 / 撤销 | V、SV 成本 | 两级 RTLIL 成本 |
| --- | ---: | ---: | ---: | ---: | ---: |
| APB 直连 | 178 | 27 / 23 | 8 / 73 / 1 | 32 / 266 / 16 | 32 / 266 / 16 |
| AXI4-Lite 经桥 | 464 | 27 / 24 | 8 / 73 / 1 | 231 / 458 / 19 | 229 / 447 / 22 |

成本为 Yosys 0.52 `synth -flatten -noabc` 的触发器位数 / 组合单元 / 最长逻辑级数。SV 的综合日志中，`bridge.phase` 被识别为状态机并转成独热编码；字级 RTLIL 未触发该转换。直接接入和经桥都覆盖了全部 16 个写掩码；AXI 写地址先到 7 次、数据先到 8 次、同时到 10 次，B/R 等待 46/52 拍。另有两次写取消：一次已到 APB，另一次只到 W 通道。

在试用库副本上将准备阶段误作访问，直连和经桥分别在第 3、5 拍沿前提前拉高 `pready`。强制全字写时，第 16、33 拍沿后本应为 `0xf01` 的 `q_pending` 变成 `1`，误清了未选高字节。逐项撤销后重放原始输入，全部通过。
