# 第 97 阶段　可选协议库与引脚检查

当工程要接入总线时，只传入所需的源码根。三个库都有独立的普通 Xumi 实现。库把“什么时候有效”和“什么时候已经交付”分开，地址表、权限、响应内容和外设副作用仍由工程决定。

| 需要复用的行为 | 源码根与入口 | 两个消费者的结果 |
| --- | --- | --- |
| [AXI4-Lite 收齐读写请求](stage-97-protocols-axi.md) | [axi_lite/lib](../experiments/stage97/protocols/axi_lite/lib/)，`io.axi_lite.inbox` | APB 桥 349 拍，双主三目标 310 拍。两者默认策略的通用综合成本与原工程一致 |
| [AHB-Lite 锁住数据相位归属](stage-97-protocols-ahb.md) | [ahb_lite/lib](../experiments/stage97/protocols/ahb_lite/lib/)，`io.ahb_lite.single_target` | 双目标 211 拍，读清采样 101 拍。压缩控制版在双目标双 RTL 多出 14 个组合单元和 4 级，选回独立标志 |
| [APB 把完成转换为本地读写使能](stage-97-protocols-apb.md) | [apb/lib](../experiments/stage97/protocols/apb/lib/)，`io.apb.endpoint` | GPIO 等待版 228 拍，定时器等待版 219 拍。与直接写等待相比少一个组合单元，最长组合路径增加 0～2 级 |

六个调用方都做了显式版本切换、回退、复位、错误响应、停顿和故障注入。主实现使用独立模型对照解释器及四种硬件输出。另将 AXI4-Lite 桥分别接到两个 APB 外设，各跑 124 拍。每组 6 读、5 写完成，另一次写在等待时复位取消。检查两侧握手和真实外设引脚，不用最后一次读回代替事务核对。

这些组件保留在 `experiments/`。协议相关的槽位、地址相位和错误节拍只对约定的子集成立，不能作为通用队列或跨域组件。这里验证单时钟、共同同步复位、32 位工程，不包含完整 AXI、AHB 或 APB 协议一致性认证。各链接列出调用方责任、限制、故障首差和复测命令。

## 从一次实际运行检查协议

在仓库根执行。工程内 `import io.axi_lite`，写成 `axi_lite.inbox(...)`。运行只需 `xumi` 和明确指定的输入。使用已有 `target` 目录保存结果。

```sh
p=experiments/stage97/protocols/axi_lite
target/release/xumi "$p/apb_bridge.xum" --library-root "$p/lib" \
  --sim "$p/short.jsonl" > target/axi97sim.jsonl
```

需要检查总线时，再用 Python 3.10+ 调用[引脚监测](../experiments/stage97/protocols/monitor.py)。`trace` 按拍号把激励和实际观测配对，要求完整成功的 `--sim` 输出，忽略激励中可选的预期字段。每行记录依次为输入、沿后、沿前。握手取沿前，初始复位和传输中复位优先。

```sh
python3 - <<'PY'
from experiments.stage97.protocols.monitor import trace
from experiments.axi_lite.protocol import check
from experiments.mcu.bridge import check_apb

with open("experiments/stage97/protocols/axi_lite/short.jsonl") as stimulus, \
     open("target/axi97sim.jsonl") as observed:
    rows = trace(stimulus, observed)
print(check(rows)["handshakes"])
print(check_apb(rows))
PY
```

这次 AW、W、B、AR、R 各一次握手，APB 完成一读一写，等待一拍。[AXI 检查](../experiments/axi_lite/protocol.py)按每个方向一个未结事务追踪请求、背压和响应。[APB 检查](../experiments/mcu/bridge.py)要求空闲命令归零，并检查准备、等待和完成时的命令。对 [AHB 采样闭环](stage-97-protocols-ahb.md)，改用同一监测模块的 `check_ahb(rows)`。它根据 HTRANS、HREADY、HRESP 检查单返回 IDLE/NONSEQ 时序、两拍错误、取消和排空。地址、掩码、写数据、局部读清等业务结果仍由各工程的独立模型核对。

协议监测在仿真输出上运行，不进入交付电路。运行 `python3 -m unittest experiments.stage97.protocols.test_monitor` 检查错误拍数、未排空或不完整的轨迹。
