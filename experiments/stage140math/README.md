# 第 140 阶段：批量求和与饱和计数

把本拍获得授权的请求字相加，累加器在达到上限后不再回绕。先直接试原生程序：

```sh
d=experiments/stage140math
x=target/release/xumi
"$x" "$d/quota.xum" --library-root "$d/lib" --sim "$d/short.jsonl"
```

[额度统计](quota.xum)默认有 3 路 4 位请求，最低 4 位对应第 0 路。第 3 拍正好累积到 63，`exceeded=0`；第 4 拍再加 1，`used` 仍是 63，但 `exceeded=1`。第 6 拍清账优先，即使当前提供 45 也不计入下一窗。另一个[传感器](sensors/calibrate.xum)在受阻时保留旧数据和旧溢出标记，允许同拍取走和替换。

两例显式导入 `trial.numeric`。组件冻结于 `5b2b7449`，见[位宽、硬件和选择依据](../../docs/stage-140-math.md)。仅参数未命中已测集合时，编译器给出 `N_UNVERIFIED_PARAMS` 提示；零个输入、零位和同宽错型仍会报错。

## 复测

在仓库根用 Python 3.11+、Yosys、Icarus 和 vvp 做独立对照。宿主脚本只负责编排、提供输入和核验；使用组件不依赖 Python。

```sh
python3 -m experiments.stage140math "$x" > target/math.json
cmp "$d/results.json" target/math.json
python3 -m experiments.stage140math.unknowns "$x"
# Linux x86-64，安装 bubblewrap；静态版按 docs/stage-7d3.md 构建。
python3 -m experiments.stage140math "$x" --isolated
jit=target/static-orc/x86_64-unknown-linux-gnu/release/xumi
python3 -m experiments.stage140math "$jit" --static-orc
```

用正式根复验时，在相应的 Python 命令末尾加 `--library-root stdlib`（使用解包版本则传包内根）；脚本按实际根切换导入。上面的 `cmp` 仅适用于冻结试用根；正式根的 `std.numeric` 比 `trial.numeric` 短两列，缺库诊断的结束列从 21 变为 19。隔离测试只挂入一份原生程序、显式 Xumi 源码、激励和默认构建所需的运行库，检查两项缺失依赖、非法参数与修复、四种输出、解释轨迹；静态版另查实际使用 ORC。硬件复测的单元、深度和诊断区间受工具版本和源码位置影响。

[整数参考](workload.py)独立按授权金额或最后一次成功采样建模。每个形状和每版客户程序均核对冷构建、热切换、回退、重复计划复用、四种输出及综合前后行为。每次只替换一个组件：

- 额度：[手写串接](manual/quota.xum) → [只换饱和](partial/quota.xum) → [再换树](quota.xum)。
- 传感器：[手写等深树与限幅](sensors/plain/calibrate.xum) → [只换树](sensors/tree/calibrate.xum) → [再换饱和](sensors/calibrate.xum)。

[未知位](unknowns.py)单独重放两个 3 位字的全部 729 种输入。解释器借用始终未收到有效沿的寄存器生成 X。综合后从外部端口直接驱动 X，以免综合器将这个激励源当作常量。

另在 Linux x86-64 上交错测量 101 轮：手写、另一份相同手写、单项替换和两项替换各用独立会话。同一程序、试用根和 96 拍输入，分别记录新进程到首个正确回复、进程就绪后首次请求、重复、保存到首错、修复到正确回复。修复在原驱动和等价的 `| 0` 之间切换以确保实际重建顶层。计时含 JSON 传输及整条轨迹核对，错误核对到源区间；不含 RTL 交付。CPU 号按主机调整。

```sh
for cpu in 8 10; do
    taskset -c "$cpu" python3 -m experiments.stage140math.edits "$x" "target/math-$cpu.json"
    taskset -c "$cpu" python3 -m experiments.stage140math.edits "$x" "target/direct-$cpu.json" --direct
done
```

第二组固定两个子模块，只切换显式文件和逻辑库导入。用 `python3 -c 'import json, sys; from experiments.stage140math.edits import summary; summary(json.load(open(sys.argv[1])))' "$d/edits-8.json"` 查看已保存的 P50/P95 毫秒和常驻进程峰值 KiB。
