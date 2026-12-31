# 64d　BufferedMeter 联合复位的交付检查

## 事前边界

只检查这份[双时钟工程](../../examples/stage64/BufferedMeter.xum)的完整数字轨迹。先验[输入协议](../stage64flow/README.md)，再与[映射回放](../stage64map/README.md)核对同一份激励和输出。保留首个违规的事件编号。检查器不在芯片上运行，也不能让两个翻转位支持独立清零。

- 从两时钟均低、两复位均高开始。后续请求在同一事件拉高两根复位。按上升沿计数，两个时钟都采到高电平后才允许释放。可分别释放，未全部释放时不接受新一轮复位请求。停钟可一直等待，若文件结束仍未完成，交付核验按不完整处理。
- 与第 60 阶段的激励一致，上升沿前保持数据和复位稳定。按本域复位判断是否允许握手。即使外部 `offer` 或 `take` 仍高，复位域必须清除自己的计数，未见沿的输出保持。双方均已采到复位后，先释放的发送端可以接受新事件。
- 检查每个域的清零、沿前握手、沿后计数、容量和未交付总量。复位清空排队和在途项。只验输入和期望值不能据此宣称实际硬件通过。使用同一向量和完整物理数字回放报告关联后另计映射证据。
- 固定 13,052 个正常事件和 6 组短测。单侧清零的奇数和偶数两组都必须拒绝，保留偶数相位掩盖故障的观测。另测提前释放、停钟、短请求、重复请求、尾部截断以及清零与握手故障。

## 从仓库根复测

先按[映射命令](../stage64map/README.md)生成 `$work/flow` 和 `$work/map`。以下使用同一个工作目录，工具仅依赖 Python 3.11+ 和仓库文件。

```sh
python3 -m unittest discover -s experiments/stage64guard -t .
python3 -m experiments.stage64guard "$work/flow/vectors.jsonl"
model="$work/map/typ_1p20V_25C"
python3 -m experiments.stage64guard "$work/flow/vectors.jsonl" --replay "$model/replay.json"
python3 -m experiments.stage64guard.matrix --flow "$work/flow" --map "$work/map" \
    --out "$work/guard.json" --compare
```

检查一条轨迹返回 0 表示通过。协议或向量错误返回 1 并报告首个不满足条件的事件，例如 `python3 -m experiments.stage64guard "$model/resets/tx-2.jsonl"` 在事件 64 报 `E_UNPAIRED`。文件或回放证据错误返回 2。批量复测要求预先固定的错误确实出现，全部符合预期才返回 0。[结果与约束](../../docs/stage-64guard.md)区分向量、映射证据和未覆盖的物理行为。
