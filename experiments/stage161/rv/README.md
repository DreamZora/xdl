# RV32：从首差回到前一次寄存器更新

## 七拍定位漏写

从仓库根运行。先在临时目录给寄存器组的写使能多加一个条件，再用相同的七拍和写入要求核对原稿。只需 shell、`sed` 和当前 `xumi`。

```sh
xumi=target/release/xumi
r=examples/rv32
w=$(mktemp -d)
sed 's/we = writeback_en,/we = writeback_en \& (dec.rd != 5),/' "$r/PipeCore32.xum" > "$w/PipeCore32.xum"
for top in "$w" "$r"; do
    "$xumi" trace "$top/PipeCore32.xum" --lib "$r/Decode32.xum" --lib "$r/Imm32.xum" \
        --lib "$r/RegFile.xum" --lib "$r/Alu32.xum" --lib "$r/Lane32.xum" --lib "$r/IrqCsr.xum" \
        --sim experiments/stage161/rv/addi.jsonl --path rd_data --sample 7 --history 2 \
        --reference experiments/stage161/rv/addi-writes.json --limit 8 --json
done
rm "$w/PipeCore32.xum"
rmdir "$w"
```

[写入表](addi-writes.json)检查整个寄存器堆 `regs.words`。最低 32 位是 x1；第 4 拍已写 x10=4096，第 6 拍应再写 x5=5，所以预期为 `(4096 << 288) | (5 << 128)`。x0 没有存储。

按运行顺序，`query.observed` 为 0、10；`reference[0].status` 为 `missing_write`、`matched`。查看 `rows` 中的 `PipeCore32.regs.we`：第 6 拍沿前的 0 和 1 分别决定了 x5 是保持还是写入。若只查当拍（`--history 0`），更早的参考要求只报 `outside_history`。

## 两种错稿的独立复验

在仓库根运行 `python3 -B -m experiments.stage161.rv "$xumi"`，重放历史基线需用原修订的源码和验证脚本，追加 `--baseline` 只查首差和探针。宿主为 Linux，需 Python 3.10+、`bwrap`、`ldd`。基线取第 156 阶段普通优化构建 `4a0af7b5`。宿主按 [R6b 手排日历](../../r6b/local/__init__.py)准备 321 拍的输入和逐引脚预期，[独立指令模型](../../r6b/local/check.py)逐拍复核日历。沙箱内只提供程序、运行库和临时输入，不挂载仓库或 Python。

逐一在 [PipeCore32](../../../examples/rv32/PipeCore32.xum) 注入[两处既有故障](../../r6b/local/faults.py)，用 `--sim` 查首差，用 `--probe` 在相同输入上核对下列控制和值，再还原并完整回放。更新位置是从 1 起的全局上升沿编号。参考值来自提交意图和实际接受的总线事务，不能从最后一次寄存器变化反推。

- **漏写 x5。** 第 6 拍沿前，地址 0x80000004 的加立即数指令提交，声明写 x5=5。在 `regs.we` 绑定处多加目的寄存器过滤，`writeback_en=1`，但 `regs.we=0`，沿后 `regs.words` 中 x5 的位置仍为 0。第 7 拍沿后两路读口都读到 0，下条加法的 `rd_data` 应为 10，实际 0。
- **误丢后继。** 第 317 拍沿前，JAL +4 跳转目标恰等于已接受的预取地址 0x80000010。虽然 `taken=1`，但 `killed` 应写 0。`next killed` 误用是否跳转代替地址比较，沿后写成 1。第 318 拍沿前，应接收的响应被 `discard=1` 拦住，`instruction` 没写入 0xfff28313，仍是 0x004002ef。沿后 `addr` 应为 0x80000014，实际 0x80000010。此时 `killed` 报 `wrong_value`，`instruction` 报 `missing_write`，最近有效写入是第 316 拍；修复后两项均匹配，最近有效写入为第 318 拍。

基线用 `2a87bb78` 的独立判据复现。冻结代码 `f49026d8` 的调试程序在隔离环境核对两种错稿与修复稿，15 组探针、三处参考更新、截断与恢复均符合上述预期。两份修复稿各通过完整 321 拍。正确的 `killed` 在第 317 拍是从 0 写入 0，仍应记录为一次写入。
