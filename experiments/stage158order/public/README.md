# 保留一段已经写好的电路，再加一项输出

两组对照只改变语句的位置。用第 156 阶段程序 `4a0af7b5` 和当前构建分别运行下列命令。`x` 指向指定程序，命令在仓库根执行。

```sh
d=experiments/stage158order/public
for form in grouped mixed; do
    "$x" "$d/$form/smooth.xdl" --lib "$d/weight.xdl" --sim - <<'JSON'
{"inputs":{"rst":1,"sample":1,"clear":0,"d":15},"expect":{"latest":0,"weighted":0}}
{"inputs":{"rst":0,"sample":1,"clear":0,"d":15},"before":{"latest":0,"weighted":0},"expect":{"latest":15,"weighted":45}}
{"inputs":{"rst":0,"sample":1,"clear":0,"d":15},"before":{"latest":15,"weighted":45},"expect":{"latest":15,"weighted":60}}
JSON
    "$x" "$d/$form/dispatch.xdl" --sim - <<'JSON'
{"inputs":{"pending":13,"allowed":12},"expect":{"valid":1,"grant":4,"blocked":1}}
JSON
done
```

基线只接受 [smooth](grouped/smooth.xdl) 和 [dispatch](grouped/dispatch.xdl) 的分组写法。交错的 [smooth](mixed/smooth.xdl) 在第 10 行 `inst`、[dispatch](mixed/dispatch.xdl) 在第 7 行 `for` 先报 `E_SYNTAX`。新写法应允许在保留已有输出的前提下就近定义计算及后续输出，不能增加状态、改变采样顺序或产生按位置覆盖。

## 公开判据

- 两抽头滤波器每个有效上升沿输出 `3 × 当前样本 + 上个有效样本`，结果为 W+2 位无符号数。即使写在 `next prior` 之后，子实例仍读取上拍的值。同步复位和清空都优先于采样和保持；每档 257 拍，含停采时的单拍清空。W=1、4、9 时，应有且仅有 `prior` 和 `acc` 共 2W+2 位状态，保留 `smooth.taps`。将 `prior` 端误接到新输入，第 2 拍沿后 `weighted` 从 3 倍满量程错成 4 倍。
- 组合请求调度从获准请求中只选择最低有效位，另报是否有被屏蔽请求。通过[独立整数模型](oracle.py)穷举 W=1、3、5 的所有掩码对，不应产生状态。把判定被拒绝请求的异或改成或，第一次被允许的 1 号掩码仍被误报阻塞，`blocked` 应为 0、实为 1。
- 在同一份轨迹上检查解释器、ORC、未保存修改和故障恢复。两种 RTL 分别独立按自身模式解析，两级 RTLIL 读回，每种格式在通用综合前后核对输出、位数和结构成本。硬件等价不代替保留工程与独立修改。

## 从仓库根复查

宿主需 Linux、Python 3.11+、bubblewrap、ldd、readelf、Yosys 0.52、Icarus 12 和 vvp。`old` 为 `4a0af7b5` 静态 ORC 构建，`jit` 为启用 ORC 的候选构建，使用可信程序。复核普通构建时去掉 `--jit`；单独重放软件路径可用 `--simulation-only`。

```sh
python3 -B -m experiments.stage158order.public "$old" --jit --baseline > target/order-old.jsonl
cmp experiments/stage158order/public/baseline.jsonl target/order-old.jsonl
python3 -B -m experiments.stage158order.public "$jit" --jit > target/order-new.jsonl
```

[复查程序](__main__.py)在临时副本替换每档 W 默认值。隔离会话只读取编译器、所需运行库、源码和输入，不挂载仓库和 Python。先用分组写法，再在相同路径覆盖为交错写法，检查未保存草稿、计划复用、注错、修复、撤回和独立冷请求。旧程序仅对分组写法执行行为和硬件验收，交错写法单独检查上述拒绝。宿主再对照 CLI 导出与隔离会话产物，引脚、组合单元、触发器与路径级数来自每份输出的 `synth -flatten -noabc`，不表示器件时序。
