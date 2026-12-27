# N4b　卷积 DMA 的 RV32I 控制程序

## 实现前固定的判据

复用 R6c 的多周期 `IrqCore32` 与单笔桥。使用同一份 [N4a 数据](../../n4a/layout.py)并将 4 KiB RAM 基址移到 `0x80004000`。同一个程序先启动 mixed，再启动 probe，分别使用 RAM 偏移 0 和 `0x800`。指令从 `0x80000000` 起，ROM 限 1 KiB，程序没有栈和运行库。所有取指和数据访问均为对齐的整字操作。

| 程序 | 发现结果 | 期望的结果状态 | 外部中断与 MRET 次数 |
| --- | --- | --- | ---: |
| poll | 读状态 | done，done | 0 |
| irq | 机器外部中断 | done，done | 2 |
| poll_retry | 读状态 | error，done，done | 0 |
| irq_retry | 机器外部中断 | error，done，done | 3 |

1. 每任务先写入并读回 `0x2004` 的基址，保存工作区首字。向 `0x2000` 写 1 启动。等待期间循环读工作区首字、加一、写回，再读 `0x1008` 的 UART 状态。两个工作字的 RAM 偏移为 `0x700`、`0xf00`，成功后各自还原原值。中断可以切入尚未完成的读改写。
2. 轮询版读取 `0x2000` 的 busy=1、done=2、error=4。中断版只在处理器正常指令边界进入直接向量 `0x80000200`，检查 mcause、mtval、mip 和结果状态。两种路径都在采样结果后写 2 确认，读回空闲。中断版另查 MEIP 已清零，执行 MRET 返回原程序。
3. 重试版要求首次任务的第一笔写突发已落地、B 返回 SLVERR。首次 error 确认后直接使用原配置重新启动。两次成功任务均抽读 INT32 和 INT8 结果区的首尾整字，包括量化末字未启用的高字节。完整结果、每次实际写入和最终 RAM 由整机另验。
4. 每个成功任务向 `0x1000` 写一个 ASCII 字符，顺序为 1、2。最后留出至少 48 条指令供 UART 发完第二帧，再检查就绪。以向 RAM 首字写入 1 的指令退休为成功终点。失败写入大于 1 的故障码。不得重复签退或以超时替代完成。
5. 分别核对每次取指、寄存器写回、分支、CSR 变化、中断入口及恢复地址。将核侧请求与 m0 的地址、数据和响应握手配对。固件核对不代替 [DMA](../dma/README.md) 的突发和末拍检查。故障样本要能识别程序截断、写回篡改、中断越界、漏确认、工作区破坏和错误结果。

## 重建与逐拍核对

[control.S](control.S) 与 [R6c 链接脚本](../../r6c/firmware/link.ld)生成的四个程序链接长度均为 588 字节，含向量前填充。补零至 1 KiB 后分别核对冻结的十六进制字和字节摘要。退出写位于 `0x80000180`，下一条指令自跳转。等待循环最多 512 轮。退出码 2～7 分别表示基址不符、等待失败、结果状态不符、结果抽读不符、UART 未就绪和中断或确认失败。

从仓库根执行以下命令。重建依赖 Clang、`ld.lld-21`、`llvm-readelf`、`llvm-nm` 与 `llvm-objcopy`，已用 LLVM 21.1.8 复测。

```sh
python3 - <<'PY'
from hashlib import sha256
from tempfile import TemporaryDirectory
from experiments.n4b.firmware import PROFILES, build, image
with TemporaryDirectory() as work:
    for name in PROFILES:
        code = build(work, name)
        assert code == image(name)
        print(name, len(code), sha256(code).hexdigest())
PY
```

[处理器检查器](audit.py)的 `check(rows, profile)` 接收开头复位到退出写退休的每一拍，元素为输入、沿后、沿前三元组。剔除退出后的复位扫描。用 [R6a 指令模型](../../interrupts/core.py)从实际下游响应和 DMA 结果电平独立重建处理器输出。对照两侧引脚、所有提交与 CSR。另从五个 AXI4-Lite 通道的握手重组完成事务，按核侧请求和退休指令核对地址、选通及数据。状态读取以 AR 接受沿为准。按任务检查工作字从初值递增和最终还原，按中断服务检查应答、恢复与重新启动。总线等待和循环次数均由本次轨迹决定。

## 反例与整机记录

用 `python3 -m unittest experiments.n4b.firmware.test_firmware` 检查各程序的冻结镜像，逐个移除必需事件，另在重试中断序列中篡改每次访问的值。处理器逐拍模型与整机预测器共享指令执行逻辑。[独立退休检查](../../r5/retirement.py)另存一份寄存器表，由操作数复算写回和分支。[指令与访存检查](../../interrupts/bus.py)另行核对取指、访问地址、掩码和数据。

用 `python3 -m experiments.n4b.firmware.faults "$work/irq_retry/vectors.jsonl"` 读取[整机运行](../system.py)保存的 irq_retry 原始记录，须含末尾 1,024 拍扫描。先验证完整运行段，再单独翻转一个沿后观测位，首差必须同时命中采样号与字段。该测试衡量监视器能否识别记录中的错误。

| 字段 | 首差采样号 | 字段 | 首差采样号 | 字段 | 首差采样号 |
| --- | ---: | --- | ---: | --- | ---: |
| m0_araddr | 2 | local_addr | 96 | mip | 2,518 |
| local_rsp_data | 3 | mem_data | 177 | mepc | 2,519 |
| rd_data | 6 | wmask | 9,721 | next_pc | 2,629 |

上述采样号从首次复位沿按 1 起算，来自本次解释器记录。重放脚本按事件定位，无需假定相同的总线等待长度。
