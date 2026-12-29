# 同核、同固件运行两档地址窗

各语言共用 [Core32](../../../examples/rv32/Core32.xdl) 与每档一份 [RV32I 固件](window.S)。[预期](expected.py)按人工核对的指令序列和寄存器、访存结果展开，复用 [R2](../../rv32/core/README.md) 的单笔请求、响应和提交时序。只用输入和预期状态推演，不读取参赛设计。仅总线和外设属于参赛实现，CPU、指令 ROM、结果 RAM 和接线测试台另计。

第 0 拍同步高复位，此后从 `0x80000000` 取指。指令和独立的 32 位结果 RAM（地址 `0x100`，初值 `0xdeadbeef`）立即接受请求。其余数据请求接到 `Trial` 的低地址和低字节，拍号模 5 为 0、1、4 时才给 `allow`。在接受沿寄存读值和错误位，下一拍交给处理器。每个上升沿前后检查取指、请求（含等待）、应答、提交、寄存器写回、访存掩码和数据、RAM、故障及外设输出，只跳过首次复位前。中断查 `irq` 电平，Core32 不执行中断服务。

固件依次向各端点写入 `a5、36、cd`（两端点档只用前两项），按端点 1、0、2 的顺序各读两次。首读返回原字节，二读必须为零。首读之和写入 RAM，再读回 x12。最后访问另一档首地址，要求出现一次错误应答，下一拍交付后进入 `fault=5`，保持故障 PC 和指令，不提交错误加载。漏写、等待时提前清零、错接应答或把旧窗口保留为别名均应在首个不一致的采样点失败。

| 档位 | 拍数（含复位） | 正常提交 | 等待拍 | 成功写 / 读 | irq 升 / 降沿拍号 | RAM 与 x12 | 故障地址 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| bus0 | 89 | 12 | 4 | 2 / 4 | 20 / 51 | 0xdb | 0x40 |
| bus1 | 123 | 17 | 7 | 3 / 6 | 25 / 79 | 0x1a8 | 0x20 |

表中等待和成功写读只计外设。回放直接载入冻结的机器字。要从源码另行核对，在仓库根执行：

```sh
mkdir -p target/stage94/cpu
for k in 0 1; do
    out=target/stage94/cpu/bus$k
    clang --target=riscv32 -march=rv32i -mabi=ilp32 -DBASE=$((32+32*k)) \
        -DCOUNT=$((2+k)) -DMISS=$((64-32*k)) -c experiments/stage94/cpu/window.S -o "$out.o"
    llvm-objcopy -j .text -O binary "$out.o" "$out.bin"
done
python3 - <<'PY'
from pathlib import Path
from experiments.stage94.cpu.expected import program
for key in ("bus0", "bus1"):
    assert program(key).image == Path(f"target/stage94/cpu/{key}.bin").read_bytes()
PY
```
