# R6c.1　通道与单槽任务的独立判据

[验收约定](../contract.md)把通道安全、任务进度和存储副作用分开。两个检查器均接收 `(inputs, post, pre)` 序列，首拍要求同步复位，允许第一拍的 `pre` 为 `None`。检查失败时 `ValueError` 中的 `sample` 从 1 开始。输出为可直接写入 JSON 的统计字典。

## 复测

从仓库根执行，仅需 Python 3.10+ 标准库。

```sh
python3 -m unittest discover -s experiments/r6c/protocol -t .
```

12 项测试使用手排引脚。下列命令另用[单槽](../single/__init__.py)与[并发](../concurrent/__init__.py)输入复测两种接口，仍是离线判据检查。实际 Xumi、RTL 和综合网表须由各自工程另验。

```python
from experiments.r6c import concurrent, single
from experiments.r6c.protocol import check, task

print(task.check(single.rows()))
for ids in (1, 2):
    print(check(concurrent.suite(ids), depth=2, ids=ids))
```

## 五通道

[`check(rows, *, depth=1, ids=1)`](__init__.py)按沿前 `inputs | pre` 采样。读写独立，各有一或两槽。每次合法握手占用或释放相应槽。地址和写数据分别按序排队，第 N 组数据总归属第 N 个写地址。两者任一先被接受就占用该写槽。即使全部写数据先到，收到地址时仍核对长度。每笔写必须先接受 AW 和最后一个 W，每笔读必须先接受 AR，随后响应才能有效。同沿允许旧响应释放槽位并补入新请求。

- 五通道分别检查等待期间 VALID 和载荷稳定。所有有效请求即时检查 32 位对齐、一至四拍 INCR、4 KiB 与低位尾掩码。停顿没有固定上限，轨迹结束仍有等待、部分写或未完响应会失败。
- 按响应 ID 选择该 ID 最早受理的一笔。不同 ID 的读拍可穿插，写响应可逆序。非独占子集拒绝 EXOKAY。SLVERR、DECERR 计入实际响应，读错后仍须完整返回其余拍。复位取消当前握手、受阻请求与已接收项。
- `handshakes`、`stalls`、`longest_stall` 分通道记录握手数、等待拍数和最长连续等待。`responses` 按二进制响应码统计 B 或 R 握手拍。`peak` 和 `cancelled` 分方向统计在途峰值和复位取消数。`handshake_order` 比较每笔 AW 与首个 W 的接受时刻，只有两者均接受后才计数。`bypass_beats` 记录应答越过更早未完成事务的握手拍数，不等同于乱序完成的突发数。
- [通道样本](test_protocol.py)枚举两笔同 ID 写、每笔长一至四拍、两个 AW 与所有 W 分拍交付的 356 种顺序。另测同沿替换、独立停顿、先数据后地址、双 ID 响应交织、跨界、错 ID、同 ID 长度错序、丢失末拍、过早应答和复位后的旧应答。

仅凭引脚无法区分等长同 ID 读数据互换、同 ID 的两个写响应互换，或旧响应在复位后恰好匹配新的同 ID 事务。需要独立数据来源和目标端记录。没有设定所有目标都会在有限拍内应答的假设。

## 单槽任务

[`task.check(rows)`](task.py)同时调用五通道检查器，并使用[公共引脚](../__init__.py)和[字节分段](../bytespec/__init__.py)复算每个非复位沿前及每个沿后应有的完整输出。检查锁存命令、逐字读回与复制、末尾掩码、读错排空、完成与错误中断时机及确认。允许最后一个结果尚未确认。通过总线只能证明交付意图，落地字节及保护区仍由目标端和完整镜像核对。

[手排七字节任务](test_task.py)先交付两拍 W 再接受 AW。第 10 拍才接受写响应。下表的变异均能通过五通道检查，单槽判据在首处偏离时拒绝。

| 改动 | 首差沿后拍 | 信号 |
| --- | ---: | --- |
| 目的地址提前一字，写入保护区 | 5 | `awaddr` |
| 末掩码由 7 改为 3，漏写一字节 | 6 | `wstrb` |
| 末掩码由 7 改为 15，越写一字节 | 6 | `wstrb` |
| 末字最低位翻转 | 6 | `wdata` |
| 提前完成或提前中断 | 9 | `done` 或 `irq` |

另检查读错后过早发写、非法任务发地址、写响应失败和复位覆盖待交付 B。任务统计区分 `starts`、`done`、`invalid`、`read_errors`、`write_errors`、`cancelled` 与 `acks`，通道统计在 `protocol` 中。
