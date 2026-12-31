# 先跑八拍调色表，再核对每块 RAM 的写沿

两路处理器各写一个 16 位色对，两路光栅游标独立读一个字节。用[八行合同](palette.toml)复现[手写寄存器表](palette_grid.xum)的同拍双写。生成物是普通 Xumi，换策略后调用方必须改变握手；不能只换生成参数而不改输入。

```sh
x=target/release/xumi
d=experiments/stage138hold
out=$(mktemp -d)
"$x" memory generate "$d/palette.toml" --out "$out/parallel"
"$x" memory generate "$d/palette.toml" --out "$out/parallel" --check
"$x" memory "$out/parallel/palette.xum" --check "$out/parallel/palette.json"
"$x" "$out/parallel/palette.xum" --events "$d/palette.jsonl"
```

[八拍样例](palette.jsonl)第 2 拍向同一位置写互补字节，低字节为 0xA5，高字节为 0xB6。第 3 拍两个写者都请求低字节，整对拒绝，读回 0xB6A5。第 4、5 拍分别重试，两游标交替停读，第 6 拍读回 0xB6AD，复位后保留。把 `parallel` 改成 `arbitrate` 并生成到新目录，原输入在第 3 事件（第 2 拍沿前）报 `E_MISMATCH`，期望 `grant=3`，实际为 1。恢复原策略后重放通过。

## 完整复验

宿主用 Python 3.11+ 作独立判据和工具编排。需要 Linux、bubblewrap、Yosys、Icarus 和 vvp、nextpnr-ice40、IceStorm；工具根重定位时设置 `XUMI_ICE_ROOT`，参见[依赖](../stage119/device/README.md)。从仓库根运行：

```sh
python3 -m experiments.stage138hold "$x" --out "$out/test"
diff -u "$d/results.json" "$out/test/results.json"
```

[独立模型](oracle.py)按字节维护颜色和每笔接受记录，不按实现拆分存储。[第三、四轮结果](../../docs/stage-138-hold.md)给出首差与硬件代价。复测目录下 `parallel/device/chip.trace` 和 `arbitrate/device/chip.trace` 可追到每沿各物理块的引脚、写前及写后内容。物理复测采用 HX8K-CT256 原始数字模型，无 SDF。
