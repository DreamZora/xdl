# 第 98 阶段　用电路结构和交付记录交叉检查跨域

**已排空的事件桥仍然不能单独清空一端。** 在同一笔事务已交付、确认也已回到发送端后，仅清发送端或仅清接收端，都在第 50 个事件多交付一次。先交付两笔再清一端，接收计数恰好正确，却仍会短暂丢失就绪。只测偶数笔或只查最终计数会漏掉问题。

- 稳定电平可用 `sync_level`，两采样沿之间的脉冲可能整段漏掉。需要逐次交付时用[事件桥](../examples/storage/event.xum)，保持请求直到源沿握手。携带数据并允许排队时用[异步 FIFO](../examples/storage/async_fifo.xum)。这两个原生通道要求共同异步断言，各域分别同步释放。
- 需要单独重启业务时，保留两端的队列、握手相位和在途确认，见[独立热重启](stage-65.md)。若通信状态也清空，需要工程另行约定恢复、丢弃和副作用，不能从两级同步推断事务安全。
- [采样、透明锁存与独立电平复位](stage-98-clocks-sampling.md)另验 791 个事件。一个状态在两个沿上更新用 [`both`](stage-98-clocks-dual.md)，默认导出仍拒绝。显式 HX1K 试用包只验证特定单比特电路复位后的二态行为，冷启动保留 4 例数字模型为 0、逻辑为 X 的差异。绑定检查现已和普通 RTL 一样定位到 `both` 的原始范围。

## 先复现重复交付

[原始错误包](measurements/stage-98/clocks/duplicate.json)绑定 XDL 1.0.1，包含一个可编译的源级反例和全部首差前缀。它把接收使能固定为 0，却仍让外部依据 `valid_out` 与 `ready_out` 接收。用下文的外部工具和当前编译器生成同一反例后，单个程序可以在空目录重放。`reproduced: true` 表示重现错误。

```sh
x=target/release/xumi
t=$(mktemp -d)
python3 -m experiments.stage98.clocks --compiler "$x" --out "$t/channels" > "$t/results.json"
"$x" --replay-bundle "$t/channels/EventBridge/duplicate.json"
```

第 34 个事件发送端接受，第 62 个事件两个域同时采样。外部已经接收，内部却没确认。沿后 `valid_out` 应为 0，实际为 1，报 `E_MISMATCH`，定位到 `event.xum:16:32` 和向量第 62 行。[检查程序](../experiments/stage98/clocks/__main__.py)另跑到第 82 个事件，确认只在第 34 个事件发生过一次源握手，第 62 和第 82 个事件各交付了一次。

## 先核对参考，再看电路

[判据](../experiments/stage98/clocks/README.md)在 `278a0e98` 登记。第 94 阶段最初的参考 `526313a6` 在本域仍处于复位时已经采对端的释放状态。第二套日历源周期 5、目的周期 2、目的相位 1，步号从 0 起算。第 15 步是外部复位撤销后源端的第三个有效沿，首次允许采对端，但参考已经打开就绪。[修订](../experiments/stage94/spec.py) `8007db50` 将首次就绪改到第 20 步，第一套日历仍为第 14 步。[双模型复核](../experiments/stage98/clocks/schedules.py)将两个日历共 1,536 步逐一和 [8c 计数模型](../experiments/stage8c/oracle.py)对照，沿前、沿后共 3,072 次一致。两个模型均不读取候选输出。

对同一批时钟请求，事件桥用双上升沿，FIFO 用源升、目的降。两套日历都分别暂停目的钟和源钟，再增加中断释放、停写、满槽受阻和可见队首被复位取消。所有观察点核对全部输出，接受与交付只看有效沿前的握手。表内含追加的定向输入，不重复累计不同输出路径。

| 电路 | 事件 | 接受 | 交付 | 共同复位取消 | 同时有效沿 | 同时收发 | 输出受阻 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 单槽事件桥 | 3,126 | 53 | 52 | 1 | 145 | 0 | 25 |
| 8 位 4 槽异步 FIFO | 3,135 | 179 | 171 | 8 | 145 | 42 | 93 |

首次复位前单独停钟，分别有 2、10 个未知输出位。正式日历从复位开始，逐位均已知，FIFO 无效时读零。两份电路普通与逐位显式解释、两种 RTL 和两级 RTLIL 各自综合前后都与预期一致。[逐项记录](measurements/stage-98/clocks/results.json)保留通用综合前后检查到的每组同步触发器数、注错位置和第一处差异。

## 为什么结构和行为都要检查

[同步链检查器](../experiments/stage98/clocks/synchronizers.py)用原始硬件 IR 对照 Yosys JSON 的实际单元端口。每位核对输入、两级连接、时钟与方向、复位来源和极性、复位值、`ASYNC_REG` 以及首级是否只驱动第二级。事件桥 6 对、FIFO 10 对，均含两个域的释放链。检查器仅支持保留这些名称的单模块、两级 `async_sync` 及 `$adff` 或对应单比特 DFF。它检查 IR 指定的链，不能从任意电路中发现全部未知跨域关系。

```sh
x=target/release/xumi
d=$(mktemp -d)
"$x" examples/storage/async_fifo.xum --emit ir -o "$d/fifo.ir"
"$x" examples/storage/async_fifo.xum --emit sv -o "$d/fifo.sv"
(cd "$d" && yosys -q -p 'read_verilog -sv fifo.sv; synth -top AsyncFifo -flatten -noabc; check -assert; write_json fifo.json')
python3 -m experiments.stage98.clocks.synchronizers "$d/fifo.ir" "$d/fifo.json"
```

| 故障注入位置 | 静态结果 | 动态首差，事件从 1 起算 |
| --- | --- | --- |
| Xumi 漏掉发送端、端点复位拆开、两端共用同钟 | `E_CHANNEL` | 未执行 |
| Xumi 跨域读取原始载荷、拿源域信号作接收使能 | `E_CDC` | 未执行 |
| Xumi 关闭发送、关闭确认、无视背压、翻转载荷低位 | 可编译 | 依次为 34、62、142、52。解释与四种输出综合前后相同 |
| SV 有效判断读取同步首级 | 首级实际有两个负载 | 42 提前有效 |
| SV 第二级直接采原始请求 | 第二级 D 接错 | 42 提前有效 |
| SV 输出再延迟一沿 | 同步链正确 | 52 未按时有效 |
| SV 仅删除同步第二级标注 | 缺 `ASYNC_REG` | 3,126 个事件全部一致，动态回放漏检 |

单侧复位另在导出的 SV 里给一侧释放链增加局部复位脉冲，与相同输入、忽略脉冲的原电路比较。两处结构错误分别定位到源域、目的域的时钟声明。奇数相位下，第 25 个事件已交付，停钟时脉冲仅作用于一侧。源侧清空时第 36 个事件失去就绪，目的侧清空时第 41 个事件失去就绪；两者均在第 50 个事件重复交付。偶数相位下，第 25、46 个事件正常交付，就绪的首次差异分别出现在第 57、62 个事件。此处 `valid_in` 在排空后一直为 0。以上结果不能推出无界活性、亚稳态概率或物理时序。

## 同步清空和即时屏蔽

[F53 的配置表](stage-82patch.md)保留 `reset none`、同域普通位和显式状态更新。[停钟脉冲](../experiments/stage98/clocks/masking.py)在第 4 个事件挂起标签 5。第 6 个事件复位电平使接口立即显示零，没有上升沿，撤销后第 7 个事件原应答重新可见。第 9 个事件在上升沿复位并同时请求换入，第 10 个事件槽位为空。10 个事件在逐位解释和四种原始输出中一致。误将同一位声明成域复位又用于组合屏蔽时，`PatchFlow.xum:16:22` 报 `E_RESET`。

另复测配置表三条 701 拍轨迹，各有 324 次接受、320 次交付、4 次取消，15 处故障按预期命中。F19、F49 复用[复位撞写沿](stage-78state.md)的 61 和 9 个事件。Yosys 转写的两级 RTLIL 在同一赋值驱动时钟与复位时仍会误写。先驱动数据与复位、同一时刻经 `#0` 再一起驱动时钟，四种输出都保留 414，删除原始复位门控后均误写为 0。提前完整时间单位会漏掉该故障。

## 完整复测

本机使用 Python 3.14、Yosys 0.52、Icarus 12.0。主试验 `362ee8ef` 使用包含 `1dc6f837` 的默认 release，历史配置表和写沿回归在修补绑定诊断前运行。采样与双沿器件复测命令见各自报告。

```sh
# 接上方生成的结果。仅在比较流中转换旧版源码后缀和生成信号前缀。
sed 's/\.xdl/.xum/g; s/xdl\$/xumi$/g' docs/measurements/stage-98/clocks/results.json | diff -u - "$t/results.json"
python3 -m experiments.stage78state --compiler "$x" --out "$t/write"
python3 -m experiments.stage82patch.check --compiler "$x" --out "$t/table" --faults
```

也可从正常通道直接复现关闭确认的反例。末条命令应在第 62 个事件退出 1。

```sh
p="$t/channels/EventBridge"
"$x" "$p/event.xum" --events "$p/events.jsonl" --known-bits > "$t/trace"
sed 's/accept link(ready_out)/accept link(0)/' "$p/event.xum" > "$t/fault.xum"
"$x" "$t/fault.xum" --events "$p/prefix.jsonl"
```
