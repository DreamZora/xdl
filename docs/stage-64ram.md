# 64e 接收域历史 RAM 与同步复位

在 [64a 的双钟工程](../examples/stage64/BufferedMeter.xum)上增加[接收侧历史记录](../experiments/stage64ram/BufferedMeter.xum)。发送端队列和跨域通知沿用原模块，16 位采样、8 位读地址、读使能均来自接收域。仅在接收上升沿且 `take & link.pending` 成立时记录当时的本地样本。没有跨域传送采样总线。

## 复位约束能说明什么

[场景](../experiments/stage64ram/related.toml)只声明两个理想时钟的关系。[时序文件](../experiments/stage64ram/budgets.xumt)给两根高有效同步复位分别指定上升沿和输入窗口。下表是冻结候选和正式版的相同结果。

| 输入 | 主钟 | 输入预算 | `register_bits` | `clocked_memories` |
| --- | --- | --- | ---: | ---: |
| tx_rst | tx_clk | 100～200 ps | 8 | 0 |
| rx_rst | rx_clk | 150～450 ps | 14 | 1 |

最后一列统计该时钟域中的存储。复位沿把读结果置零、写指针置 255 并禁止写入，保留 256×16 位内容。把第二行预算错误地参考到 tx_clk，驱动报 `E_TIMING_TARGET` 并指出应使用 rx_clk。两个时钟及 I/O 预算齐全，Timing IR 仍为 `sta=not_run`。显式验锁后运行 `ihp.sg13g2:dual`，该包缺存储时序弧，返回码 2，诊断 `E_UNMODELED: BufferedMeter: memory timing arcs`，没有发布报告。

## 从输入到实际网表

[独立数组](../experiments/stage64ram/__init__.py)先读旧字再提交本拍写入。读使能关闭时保持读结果。前 13,052 个事件逐项复用 [64a 参考模型](../experiments/stage64flow/__init__.py)的所有原始输入和预期输出，产生 149 次写入。排空后每七个同时上升沿发一个事件，补写一整圈。两域再同步复位一次，随后停发端时钟，接收端顺序读遍全部 256 个不同的字。合计 21,248 个事件，含 149 次同址读写、498 次读保持、6 次指针回绕。另有 398 个接收停钟的时隙仍有写请求，指针保持。

事件 338 的未交付通知与复位相遇，地址 255 上的旧字为 33959，复位屏蔽样本 3117。到事件 390 又向该地址写 23163，`read_old` 仍返回 33959，指针回到 0。这一处同时检查了复位写保护、存储保留和同拍读写顺序。

解释器按位核对包括初始未知位在内的全部事件。显式指定并验锁 [ice40.ram](../extensions/ice40/ram/package.toml)，同一展开 IR 经两种输出送 Yosys。两路用同一份固定摘要的 iCE40 模型在 Icarus 回放。两域先后采到复位，物理对照从事件 6 起，含 3,022 个发送上升沿和 3,088 个接收上升沿。

| ice40.ram:map | SB_RAM40_4K | SB_DFFE | SB_LUT4 | 一致事件 |
| --- | ---: | ---: | ---: | ---: |
| 直接 RTLIL | 1 | 17 | 52 | 21,243 |
| `--logic` 门级展开 | 0 | 4,096 | 3,967 | 21,243 |

表中只列三类单元，[完整归档](../experiments/stage64ram/results.json)另列其他触发器和进位单元。硬块读数据 16 位都驱动有效逻辑，读写时钟、读使能和 8 位读地址共 11 处连接一致。互换读地址低两位后，两处连接均报错，事件 146 首次读到全未知，共 8,836 个事件不同。展开路径没有硬块引脚检查。

存储无初始镜像，正确路径只读取已写字。以上覆盖综合后数字模型，未验证上电内容、布局布线、器件容量适配或路径裕量。门级展开用于对照资源代价，不能据此认定可装入 HX1K。

## 从仓库根复测

```sh
python3 -m unittest discover -s experiments/stage64ram -t .
cargo build --release --locked
. target/p38/env.sh
python3 -m experiments.stage64ram --compare
```

第一条仅用 Python 3.11+ 重建参考和核对归档。实跑还需 Yosys、Icarus、`XUMI_ICE_ROOT` 下固定的 `share/yosys/ice40/cells_sim.v` 和 `XUMI_LIBERTY` 指向的 SG13G2 库目录。默认程序为 `target/release/xumi`，可加 `--compiler` 指定其他候选。`--compare` 输出程序摘要的变化，其他归档字段必须一致。网表对比沿用 52m 的 Yosys 安装前缀归一化。首次归档的程序摘要以 `693db195` 开头。第 66 阶段用正式版 `73b3cd21`（程序摘要 `cab4da59`）和 `ice40.ram` 1.1.0 重新归档，两种映射的网表、逐事件回放、读地址错接和时序诊断均与首次结果一致。
