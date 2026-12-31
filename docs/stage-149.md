# 第 149 阶段：先限定读写行为，再比较存储实现

**两个写者共享一张表时，先问调用者能否等待，再统计一次要等几拍。** 例如两路 16 位写、两路独立的 8 位读，每个写端可以单独重发。用同一个程序比较两种地址分布：

```sh
x=target/release/xumi
d=experiments/stage149/device
"$x" memory select "$d/capture.toml" --requests "$d/sparse.jsonl"
"$x" memory select "$d/capture.toml" --requests "$d/dense.jsonl"
```

每批最多两笔写。冲突很少时，按粒度记录最近写者的并行实现用 46 拍完成，奇偶分银行用 48 拍。争用密集时，同一批数分别要 78 拍和 64 拍。若只有两块 HX8K RAM，优先用轮转，两个负载都是 66 拍。[逐脚与位流核对](stage-149-device.md)表明，分银行和轮转声明的总 RAM 位数相同，前者却要用四块 RAM。

`fastest_on_trace` 列出符合要求且在本批请求中拍数最少的全部候选。它不决定采用哪个实现，也没有把时钟周期、布线或最大吞吐率混进拍数。

## 指定合同与负载

[示例](../experiments/stage149/device/capture.toml)使用[第 138 阶段的尺寸合同](stage-138.md#接线与沿上的含义)，去掉 `policy`。两个宽度必须嵌套，`depth` 按较宽的字计，`mask_grain` 必须整除窄口。单个上升沿时钟，同步高复位清读口并恢复初始仲裁顺序，禁止新写，保留存储。各读口独立使能、读旧、延迟一拍；停读保持，越界读零。所有候选从第一次复位开始比较。

| 条件 | 可选值和筛选规则 |
| --- | --- |
| `addresses` | 默认 `"independent"`，读写分别使用 `ra`、`wa`。等宽两读两写可指定 `"paired"`，每对共用一个地址，端口换为 `addr` |
| `initial` | 默认 `"unknown"`，逐位比较部分未写的读值；`"prefill"` 要求本负载每次有效读取前已写完目标字；`"zero"` 需要初值为零，现有候选都不满足 |
| `read_mode`、`latency` | 省略时按 `"read_old"`、1 执行。要求其他行为时拒绝，不会偷偷插入旁路或额外状态 |
| `collision` | 默认 `"any"`，允许不同重试协议。若需要相交时双拒绝，用 `"reject_pair"`；必须接受其中一笔，用 `"grant_one"` |
| `throughput` | 默认 `"any"`。要求不同奇偶银行同时写，用 `"distinct_banks"`；要求任意不相交写都同时接受，用 `"disjoint"`。根据实现能力筛选，不由输入是否刚好避开冲突决定 |
| `max_ram_bits`、`max_banks`、`max_register_bits` | 模块展开后的逻辑上限，分别针对声明 RAM 位、银行数和含同步读口的寄存器总位数。外部候选的逻辑计数只描述模拟用 Xumi，实际资源看 `macro.inventory` |
| `max_cycles` | 只限定这批请求，计入复位、停顿、重试和读回。例如设为 45，两份示例均无合格项 |

[请求文件](../experiments/stage149/device/sparse.jsonl)每行是全部输入引脚的 JSON 无符号整数，省略 `clk`，不包 `inputs`，首行 `rst=1`。端口 0 在低位；写地址按写字编号，掩码每位控制相邻的一个粒度，低位在先。单写口的 `we`、`grant` 各一位。复位、写使能为零、掩码全零或地址越界均不申请写入。

沿前 `grant` 决定本次接受，沿后授权可能已改变。拒绝的有效写按端口号从低到高分别单独重发，重试拍禁读。下一批在本批全部完成后到达。若调用者不能遵守这一约定，应改用自己的回放；不能将 `collision="any"` 下的不同策略当作逐拍等价电路。重叠写的最终值也可能随授权顺序而变。

## 选择并验锁

| `--select` | 允许的请求与结构 |
| --- | --- |
| `single`、`replicate` | 一写一读用前者。一写多读用后者，每个读者持有一份副本；无写冲突 |
| `arbitrate` | 两写者即使写不同地址也最多接受一笔。复位后 0 先，单次获准后转给对方 |
| `banked` | 两写者按宽行奇偶分银行，深度至少 2。异银行同时接受，轮次不变；同银行按轮转处理，即使同一行的掩码互补也需重发 |
| `parallel` | 各写者持有独立副本，按掩码粒度保留归属。写到相同粒度则整对拒绝，其他双请求都能同时接受 |
| `macro` | 显式提供[真实扩展任务和数字模型](stage-149-macro.md)，限等宽两路共址、预填后读、重叠双拒绝。没有 `--macro PROFILE.toml --trust` 不运行外部工具 |

`grant` 未全开可能只是端口忙，`collision` 仅表示两个有效写命中同一粒度。报告中的 `cycles` 是实际比较过的上升沿数，`retries` 是多出的沿数，`accepted` 和 `dual_grants` 分别累计写入笔数与双授权沿数。逻辑资源分别看 `ram_bits`、`register_bits` 与 `read_register_bits`。

```sh
out=$(mktemp -d)/bank
set -- memory select "$d/capture.toml" --requests "$d/dense.jsonl" --select banked --out "$out"
"$x" "$@"
"$x" "$@" --check
"$x" memory "$out/capture.xum" --check "$out/capture.json"
```

不指定 `--select` 只比较。指定后向**新目录**一起交付普通 Xumi、逻辑银行合同和 `selection.lock`；选择硬宏另交付 `mapped.v`。锁固定输入合同和请求字节、选中候选的行为统计、宏核验依据及交付物身份。追加 `--check` 重新生成、执行并核对，不会修改旧目录。只改了写数据，即使资源和重试拍数没变也要重新选定。最后一条 `memory FILE --check` 只核对逻辑银行结构，不代替选择验锁。

- 退出 0：`compared`、`selected` 或 `checked`。无合格候选或指定项不合格时返回 2，`status="rejected"` 并逐项给出 `reason`。另有合格项也不会改选。
- 参数、文件、输入格式或交付物异常返回 1（`E_MEMORY_SELECT`）。读取实际引脚后发现的不匹配列在候选原因中。修正源输入后可重试；重建新版本须换新目录。

## 验收依据

[原生命令与故障测试](../tests/memory_select.rs)覆盖可变掩码、局部未知、吞吐要求、同成本换输入、257 位复制和恢复。选择器 `7635dd10` 用[平铺逻辑模型](../src/commands/memory/select/replay.rs)与每个实编候选逐沿核对实际授权、掩码碰撞、读值及已知位，再比较重试和结构成本，不依赖器件名称。

- [独立布局回放](../experiments/stage149/layouts/README.md)：五档共 2,761 拍，另用独立模型核对解释器、双 RTL 与两级 RTLIL 综合前后。原双写策略的生成产物保持不变。
- [独立器件回放](stage-149-device.md)：每组每个策略均有 56 次逻辑写、112 次物理落地，另查重复写和恢复。仅统计该目标的一个布局种子，不推断其他器件时序。
- [硬宏准入](stage-149-macro.md)：显式指定包、输入和工具。先核对宏引脚和实际写入，再对照用户负载；在第 3 个事件抓到原包轨迹未覆盖的错授权。黑盒、缺模型、端口不匹配和失锁均不可交付。
- [隔离复测](../experiments/stage149/README.md#直接选择与复验)：实际选中稀疏并行和密集分银行，分别通过 91 和 127 次复位后观察，拒绝超预算和过期锁后恢复。
