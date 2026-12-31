# 多路测量先成组，再交给各自会停顿的消费者

要同时采集 N 路等宽数据，并保证每个消费者各收到一次完整元组，可试用 [sample_group](../experiments/stage97/additions/scatter/sample_group.xum)。调用时指定实验根，N 和 W 分别设置路数和每路位宽。下例的三路输入分两次到齐，最慢的一路拿到数据后，下一组同沿补入。

```sh
d=experiments/stage97/additions/scatter
target/release/xumi "$d/sample_group.xum" --library-root "$d/lib" --sim "$d/demo.jsonl"
target/release/xumi "$d/sample_group.xum" --library-root "$d/lib" -P N=5 -P W=17 --emit v
```

第 2、3 拍依次接收第 0、2 路和第 1 路。元组按低位起排列，值为 1 + 2×32 + 3×1024 = 3137。第 4 拍沿后 `available=111`，第 5 拍两路取走，沿后只剩 `100`。第 6 拍沿前最后一路取的是旧值，沿后 `available=111` 已对应下一组 1。第 7 拍排空。

## 选用条件

显式 `import trial.distribution`，两个模块可独立选择路数。上升沿同步高复位优先，复位沿取消在途项，不计交付。输入有效且未获准时须保持，复位可撤回。首次复位前不保证输出有效。复位后无效载荷输出为零。

- [rendezvous](../experiments/stage97/additions/scatter/lib/trial/rendezvous.xum) 为每路保留一个 W 位词及一个占用位，N×(W+1) 位状态。第 i 路从位 i×W 开始。所有词到齐后才允许整组交付，同沿可补入下一组任意子集。少一项时只能等生产者补齐或显式复位。这一接口不提供帧号匹配或超时丢弃。
- [broadcast](../experiments/stage97/additions/scatter/lib/trial/broadcast.xum) 保存一个 W 位词及 N 个未确认位。这里传入的 W 是整组宽度。已经接收的消费者不得再得到同一项，最后一次确认可同时接受新词，慢消费者会阻塞下一组。
- 两者都无直通，串联后从最后一路输入接受到最早输出交付相隔两个上升沿。全速可每沿一组。反压由下游组合传至上游。样例的 `copies` 为 N²×W 位，状态为 2N×(W+1) 位。若仅两路且宽度不同，沿用 [XJoin2](../experiments/stdlib/std/XJoin2.xum) 分别给 A、B 定宽更直接。

## 逐拍验证与成本

[判据](../experiments/stage97/additions/scatter/README.md)冻结于 `f816250e`。[独立模型](../experiments/stage97/additions/scatter/oracle.py)按各路队列登记已接受项和未交付副本。四档合计 1,155 拍，每拍分别比较沿前与沿后，包括首次复位前的未知输出。解释器、双 RTL 和两级 RTLIL 各自综合前后与预期一致。硬件回放先用对应语言读取，RTLIL 经 Yosys 写出仿真用 Verilog。下表为 Yosys 0.52 的 `synth -flatten -noabc` 结果，四种输出各自计数相同。深度为通用逻辑级数。

| N × W | 拍数 | 进入广播的组数 | 各路实际交付 | 同沿替换 | 触发器 | 组合单元 初版 → 当前 | 深度 |
| --- | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| 1 × 1 | 287 | 115 | 112 | 86 | 4 | 12 → 10 | 6 |
| 2 × 8 | 288 | 92 | 91、89 | 66 | 36 | 69 → 65 | 7 |
| 3 × 5 | 289 | 80 | 79、79、77 | 65 | 36 | 91 → 85 | 8 |
| 5 × 17 | 291 | 75 | 73、74、73、75、73 | 60 | 180 | 561 → 551 | 9 |

例如五路试验中，分别有 2、1、2、0、2 份未取副本被复位取消，最终各路排空。二路 [原调用](../experiments/stage97/additions/scatter/pair_group.xum)用 `728c782b` 的 XJoin2 与 XFork2，使用同样的 288 拍及中间观察口。初版 `785f7281` 按整向量更新占用位，比原调用多 4 个组合单元。改为用各路空闲条件分别使能占用位，广播则把整组装入信号复制到各路与待确认位取或。`4b691ff3` 的二路面积与深度均回到原调用的 36、65、7。见[初版数据](measurements/stage-97/additions/scatter/first.json)及[逐项复测](measurements/stage-97/additions/scatter/results.json)。

最初调用例将实例命名为保留字 `send`，两份调用均在第 15 行第 25 列报 `E_SYNTAX`，已改用 `fanout`。删除实验库根触发 `E_IMPORT`，N=0 触发 `E_PARAM`。三路注错逐项查首差，四种输出综合前后的错误轨迹和解释器一致。

| 注入 | 首差 | 引脚及预期 → 实际 |
| --- | --- | --- |
| 未到齐就成组 | 第 2 拍沿后 | group_valid 0 → 1 |
| 交换低两路 | 第 6 拍沿后 | group_data 011111010010100 → 011111101010011 |
| 漏等最后一路 | 第 8 拍沿前 | group_ready 0 → 1 |
| 重复向已取走的路交付 | 第 8 拍沿后 | available 100 → 111 |
| 禁用同沿替换 | 第 20 拍沿前 | group_ready 1 → 0 |

**保留实验。** 等宽扩展不需要新增语言规则。已验证上述一类组合调用，尚无第二领域、独立保留工程和成对修改证据。实测范围限于初始未知状态和复位后的已知输入，通用综合结果不能推断器件时序。

从仓库根复测使用 Python 3.10+、Icarus 12.0、Yosys 0.52。第一条检查已归档数据，第二条使用当前构建全量回放。

```sh
python3 -m unittest experiments.stage97.additions.scatter.test_distribution
python3 -m experiments.stage97.additions.scatter --compiler target/release/xumi > target/scatter.json
diff -u docs/measurements/stage-97/additions/scatter/results.json target/scatter.json
```
