# 任意项数的分组转换

## 公开判据

基线 `18f0c1b2` 的 `gather` 与 `scatter` 要求每组凑齐，调用者必须补尾并区分填充、真实的零和帧结束。这里测试一个用普通 Xumi 写的候选：同一上升沿域，将每次最多 A 项的输入重新分成每次最多 B 项。A、B 均为正，互不要求整除。

- 低下标先到。输入掩码可稀疏，只保留置位的项，值本身可为零。输出掩码从低位连续置位，未用项为零。不满组只在帧尾交付。帧尾没有剩余项时仍交付一个 `keep=0,last=1` 的空结束拍；非尾的全零掩码不产生输出。不能跨帧拼组。
- 每次上升沿前分别按两侧的有效和就绪判断接受与交付。输出没有直通；停顿时保持全部输出。沿上先交付旧项，若此后无待交付的尾标且剩余项少于 B，允许同沿接下一拍。同步高复位优先，清除在途帧，不记握手。
- 公开对照一：分段记录的压缩转送。记录含落盘字节及另一个有独立含义的标志；接收端检查顺序、重复值、稀疏掩码及空结束拍。
- 公开对照二：有符号信号采集。输入被选中才计入窗口，接收端按每次实际交付统计负数，防止部分组或停顿重计。
- 独立预期使用队列记录已接受项，不按寄存器布局更新。分别检查沿前与沿后、两种 RTL 和两级 RTLIL 的综合前后回放、非法参数与错接、故障恢复、资源和反压路径。只用正式确认过的调用验证公开配置，不从采样组合推导其他参数也已通过。

## 直接运行两个调用

在仓库根，给 `x` 赋值为当前程序。每份 [12 拍记录](records.jsonl) 或 [12 拍样本](samples.jsonl) 直接由同一个 `xumi` 读取。

```sh
d=experiments/stage148flow
"$x" "$d/records.xum" --library-root "$d/lib" --sim "$d/records.jsonl"
"$x" "$d/samples.xum" --library-root "$d/lib" --sim "$d/samples.jsonl"
"$x" "$d/plain/samples.xum" --lib "$d/bit_buffer.xum" --sim "$d/samples.jsonl"
```

在 [记录调用](records.xum) 第 2 拍沿后，`dst_valid=1, dst_keep=0, dst_last=1`。第 3 拍停顿，第 4 拍交付空结束拍并接收一个值为零的真实项；此时沿后 `dst_keep=1`。[采样调用](samples.xum) 第 10 拍阻塞，不能重复计入队首的两个负数。仅使用 `keep` 判断输出是否存在，或者仅用 `valid` 统计交付，都会出错。

## 复测完整轨迹

宿主需要 Linux、Python 3.10+、bubblewrap、Icarus 及 Yosys。下面三条命令依次针对普通程序、静态 ORC 程序和[部分未知位](unknown/README.md)。最后一条需要启用了 ORC 的程序。全部命令的 `--library-root` 默认指向本目录的 `lib`，也可显式传入已收录同一组件的 `stdlib`；此时调用改成 `import std.stream as flows`，原根不参与搜索。

```sh
python3 -m experiments.stage148flow "$x"
python3 -m experiments.stage148flow "$jit" --static-orc
python3 -m experiments.stage148flow.unknown "$jit"
```

前两条可加 `--simulation-only` 跳过外部 EDA。两版都核对 V1、四份硬件产物的生成、IR 中两端的形状与类型、非法参数、错型、漏报尾标、重复计数、冷诊断与修复。静态版额外在没有系统库和 Python 的目录里运行两种引擎。硬件回放用 Yosys `synth -flatten -noabc`，检查原始和综合后结果；`splitnets` 只拆内部线，拆线前后核对引脚、FF、组合单元、最长级数和反压路径。详见 [逐档记录](results.jsonl) 和 [结论](../../docs/stage-148-flow.md)。

## 交错修改补码宽度

```sh
taskset -c 8,9 python3 -m experiments.stage148flow.measure "$x" /tmp/flow-a.csv
taskset -c 14,15 python3 -m experiments.stage148flow.measure "$x" /tmp/flow-b.csv
```

需要 Linux /proc、两个可用逻辑核，CSV 路径须不存在。每窗首次请求用 9 位，后续 101 次交替 6、9 位。位串版和组件版各用一个常驻进程。冷窗口含新进程启动；常驻改参从发送请求开始；都到读完并核对输入对应的完整沿前、沿后回复为止。复用窗口立即重发同一请求，要求计划命中；另开常驻进程只编译不重放，用作定位。每次变宽都应重建两个定义。两组计时不可相减当成纯仿真性能。
