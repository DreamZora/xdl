# R6c.4　共享 RAM 的三组固件

两种处理核使用同一入口 `0x80000000` 和直接中断向量 `0x80000200`。ROM 与 RAM 各为 1 KiB，均按小端排列。固件不使用栈。下表以 RAM 基址 `0x80004000` 为零点。区间均含首尾字节。

| 偏移 | 初值 | 成功条件 |
| --- | --- | --- |
| `040..13f` | 第 i 字为 `0xc0804000 + i * 0x01010101`，i 从 0 到 63 | 保持原值 |
| `200..2ff` | 每字 `0x3cc3a55a` | 从源起点复制 253 字节。末字为 `0x3cc3a53f` |
| `3f0..3f7` | 零 | 两个 32 位计数依次为中断数和错误数 |
| `3f8..3fb` | 零 | 仅 race 反复读出、加一并写回 |
| `3fc..3ff` | 零 | 完成写入 1，失败写入大于 1 的值 |
| 其他 | 每字 `0x3cc3a55a` | 保持原值 |

源区 256 个字节互异，每个字节和对应的目标初值都不同。最后一拍只改最低字节。CPU 依次向[控制窗口](../control/README.md)写入源地址、目标地址、字节数和启动命令 1。DMA 的 done 或 error 直接驱动 MEIP。中断服务检查外部中断原因与状态，写命令 2 确认，再读取状态与 mip 确认电平已清除。通过 MRET 恢复被中断的程序。

| 固件 | 等待期间 | 中断顺序与计数 |
| --- | --- | --- |
| quiet | 仅读控制页状态 | done，计数 1、0 |
| race | 反复读写 scratch，最后一对访问可跨中断 | done，计数 1、0 |
| retry | 仅读控制页状态 | 测试台仅在第一段写入已落地后将首次 B 响应置为 2。收到 error 后确认并使用原配置重新启动，再收到 done。计数 2、1 |

三组都由中断服务通知主程序完成。随后 CPU 按地址递增交错读取全部 64 对源字和目标字，检查末字高三字节，另查偏移 `03c`、`140`、`1fc`、`300` 的四个保护字。外部检查器另行验证完整镜像、实际写入和每条退休指令。最后依次写中断计数、错误计数和退出码，停在自跳转。退出以最后一个字的存储指令退休为准。未见退出时由测试台判定超时。

## 独立检查与重建

从仓库根用 `python3 -m unittest experiments.r6c.firmware.test_firmware` 跑[指令级测试](test_firmware.py)，只需 Python 3.10+。测试复用[机态指令模型](../../interrupts/core.py)，按取指次数安排中断，在 race 的第二次 scratch 读写之间切入。检查实际 MRET 的返回地址、计数、末态和失败码，并注入源区、目标区、尾字节、保护字损坏以及确认后中断未撤销等故障。这一步不模拟总线延迟、仲裁和 DMA 通道。

| 退出码 | 含义 |
| --- | --- |
| 1 | 成功 |
| 2 | scratch 读写与累计次数不一致 |
| 3 | 中断数、错误数或 MRET 后的 mstatus 不符 |
| 4 | 前 63 对源字或目标字不符 |
| 5 | 末对源字或目标字不符 |
| 6 | 四个边界保护字之一被改动 |
| 7 | 中断来源、顺序、结果状态或确认后的清除检查失败 |

[镜像接口](__init__.py)的 `data()` 生成共享 RAM 初值。`image(profile)` 只读目录内的三份冻结 `.hex`，每行一个 32 位字。两者均返回 1024 字节。`build(work, profile)` 用 [copy.S](copy.S) 和 [link.ld](link.ld) 在指定目录重建 ELF，检查入口、架构、未解析符号和代码长度，再补零并与冻结镜像逐字比较。quiet 和 race 的链接长度为 604 字节，retry 为 632 字节，均包含中断向量前的填充。三组退出写地址指令均位于 `0x80000180`，终止自跳转位于 `0x80000184`。

下列复测需要 Clang、`ld.lld-21`、`llvm-readelf`、`llvm-nm` 和 `llvm-objcopy`，已用 LLVM 21.1.8 运行。

```sh
python3 - <<'PY'
from hashlib import sha256
from tempfile import TemporaryDirectory
from experiments.r6c.firmware import PROFILES, build, data
print("DATA", sha256(data()).hexdigest())
with TemporaryDirectory() as work:
    for name in PROFILES:
        print(name, sha256(build(work, name)).hexdigest())
PY
```
