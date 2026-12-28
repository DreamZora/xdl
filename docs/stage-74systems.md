# 第 74 阶段的系统轨迹复核

[预登记](../experiments/stage74systems/README.md)在优化前固定四组真实输入。独立复测使用 release 程序，完整摘要见[前缀](../experiments/stage74systems/short.json)和[全程](../experiments/stage74systems/full.json)。这是计时前的正确性检查，不为候选版本背书。

| 工程与配置 | 完整行数 | 每行输出数 | 另核对的沿前行数 | 故意翻转一位后首次报错 |
| --- | ---: | ---: | ---: | --- |
| 流水核与 DMA，`pipe/race` | 3,031 | 147 | 3,030 | 第 122 拍，两主机同时请求的 `grant_dma` |
| 阵列与共享 RAM，`irq` | 8,153 | 174 | 8,152 | 第 342 拍，首次握手的 `a_word` |
| 双时钟 MCU，`handoff` | 24,001 | 6 | 不适用 | 第 258 个事件，看门狗的 `wd_reset` |
| 256×16 RAM，掩码旁路 | 9,546 | 2 | 9,545 | 第 843 拍，撤去写使能后读回的 `q` |

四组各取 2,048 行的前缀与完整轨迹分别重放，前缀不再累加到完整覆盖。完整运行核对 44,731 行沿后或事件后结果，另核对 20,727 行沿前值和三个首拍未观测值。四项故障都只改变预期，程序应保留此前全部正确回复，在首差处以 `E_MISMATCH` 退出，不输出后续回复或成功汇总。表中行号从 1 起。此处测的是检查与诊断能力，不能当作四个电路缺陷。

- R6c 和 N4b 使用独立模型生成所有端口及最后的地址扫描。完整输入含沿前预期，与[原 R6c](../experiments/r6c/results.json)及[原 N4b](../experiments/n4b/results.json)对应项的摘要逐字节相符。
- R8 使用[原四路硬件记录](../experiments/r8/hardware/README.md)的时间戳及 UART 帧规则重建六路外部信号，核对原摘要。前缀已覆盖看门狗和 GPIO，尚未触发 UART 发送。完整运行包含 `52 38 0a` 三帧及静默尾段。这里没有重跑外部综合，也未用引脚轨迹推断内部状态。
- RAM 使用[原工程与镜像](stage-60ram.md)，按[独立模型](../experiments/stage60ram/__init__.py)逐位更新。此处以隐式上升沿回放，分开检查沿前、沿后和撤去写使能时的结果。原实验另测显式电平、物理引脚和门级模型，两者行数不能直接比较。

## 核对新程序

从仓库根运行以下命令。通过后保留候选的真实摘要，与原程序分开报告。跨版比较只比相同检查强度，正式计时与这里的额外沿前校验分列。

```sh
python3 -m unittest discover -s experiments/stage74systems -t .
python3 -m experiments.stage74systems --compiler "$compiler" --full > target/systems74-check.json
python3 - <<'PY'
import json
from pathlib import Path
old = json.loads(Path("experiments/stage74systems/full.json").read_bytes())
new = json.loads(Path("target/systems74-check.json").read_bytes())
print(old.pop("compiler"), new.pop("compiler"))
if old != new:
    raise SystemExit("system input, observation or first failure changed")
PY
```
