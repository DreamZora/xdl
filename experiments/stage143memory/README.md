# 第 143 阶段：高位掩码、混宽镜像与独立时钟

## 预登记判据

基线 `75f7ce8e`。在 ORC 的隐式沿与显式事件两条执行路径上，单个存储字宽度超过 128 位时，不能要求工程手动分块。两题分别用独立整数与逐位模型作判据：

- **系数修补**：同一个时钟沿按位更新 257 位系数，查看改动前和改动后的字；另读 512 位 ROM，混合不同步长的镜像、状态和输出。检查第 256 位、跨 64 位边界的掩码、同址读写、非二次幂深度、停读、复位和越界；在常驻请求中故意改错最高位期望，核对最早偏差与复用恢复。
- **双钟快照**：上升沿更新未初始化的 512 位 RAM，下降沿独立读取。先只写最高位及少数跨字位，全部未知位必须保留到实际补写，再测停钟、单侧复位和同刻两沿。全零掩码不是写；把同址同刻的零掩码改成仅最高位有效，必须报碰撞并保留正确前缀。

同一批合法输入对照解释器和显式 ORC，检查实际引擎。单钟题核对隐式沿前后和显式事件，双钟题用显式事件。用 `--known-bits` 区分零和未知位。两题分别解析双 RTL，用 Icarus 与 Yosys 回放 Verilog、SystemVerilog 和两级 RTLIL 综合前后的逐位结果；碰撞诊断不作物理时序承诺。

## 直接试用

从仓库根运行。使用带 LLVM ORC 的 `xumi`，输入只有模块、两份镜像和两拍激励。沿前取地址 0，第 2 拍沿后 `prior` 为 2²⁵⁶ + 5，掩码清除第 256 位后 `fresh` 为 5，`refword` 仍为 2⁵¹¹ + 5。

```sh
jit=target/static-orc/x86_64-unknown-linux-gnu/release/xumi
d=experiments/stage143memory
"$jit" "$d/patch.xum" --image COEFF="$d/coeff.hex" --image LEVEL="$d/level.hex" \
    --engine orc --sim "$d/demo.jsonl"
```

## 复测

完整运行需 Linux、Python 3.10+、bubblewrap 与用户命名空间、Icarus Verilog 12（含 vvp）、Yosys 0.52。命令从仓库根运行：

```sh
python3 -m experiments.stage143memory "$jit" --static-orc
```

`--static-orc` 将两种引擎的仿真限制在只挂载程序和输入的隔离目录内；硬件回放由宿主执行。动态 ORC 版去掉该选项。若只复验受影响的仿真路径，追加 `--simulation-only`；重放旧版硬件基线和解释器时用 `--interpreter-only`。这两种都是部分检查。

四种输出并行核对。512 位逐位写掩码使 Yosys 在合并端口前产生大量临时写口，综合预算每次 300 秒，vvp 每次 180 秒。超时按工具未完成处理。
