# 掩码写入后的旧值、新值与未知位

从仓库根使用支持 LLVM ORC 的 `xumi`。下面两例直接运行，不需要 Python。把 `--engine orc` 换成 `--engine interpreter` 即可改用解释器。

```sh
d=experiments/stage141ram
x=target/release/xumi
"$x" "$d/palette.xum" --image "COLORS=$d/colors.hex" --image "LEVELS=$d/levels.hex" \
  --engine orc --sim "$d/short.jsonl"
"$x" "$d/capture.xum" --engine orc --sim "$d/samples.jsonl"
```

- [调色表](palette.xum)：两个 13 字 RAM 接收相同的逐位写入，一个读旧值，一个读新值。另有同步和组合 ROM。第二拍对第 0 项写低两位，沿后 `prior=1`、`preview=2`、`intensity=9`、`delayed=5`。
- [分段采样](capture.xum)：7 字无镜像 RAM，下降沿独立更新两个 6 位半字。第三拍写高半字前，低半字已知，读回 35。改用 [trouble.jsonl](trouble.jsonl) 在该沿前读整字，必须在返回两拍后报 `E_UNINITIALIZED`。第五拍复位禁止新写入，不清空存储。

## 复测

Linux、Python 3.11+ 标准库；静态构建隔离另需 Bubblewrap。脚本在宿主机生成向量和独立预期。两个例子分别按[单表逐位模型和两段独立存储模型](oracle.py)计算每拍的沿前、沿后值，还检查无效地址、停读及复位。每题 2,053 拍，经 CLI 和 V1 各复跑两引擎。第 1,026 拍故意改错一个沿前预期，后接坏行，核对首错、完整前缀和恢复。采样例另同时注入第 2 拍预期错误与第 3 拍未知读，要求先报第 2 拍且只交付第 1 拍。

```sh
python3 -m experiments.stage141ram "$x"
python3 -m experiments.stage141ram "$jit" --static-orc
```

`$jit` 为静态 ORC 的程序路径。第二条在只挂入程序与工程输入的环境中执行 CLI 和 V1，含未知位故障，以及用未保存编辑把 `read_new` 改错成 `read_old` 并撤回。第 2 拍必须发现 `preview` 从 2 变成 1，撤回后用新计划恢复。在隔离外另用同一程序测试文件原地改写：同名镜像换色、注入坏行、恢复后命中上次成功计划、撤回。每次有效请求比较 260 拍。

## 比较冷、热等待

选一颗空闲逻辑核。Linux 需要能读取子进程的 `/proc` 统计。结果路径须尚不存在。

```sh
taskset -c 10 python3 -m experiments.stage141ram.measure "$x" target/ram-windows.json --baseline "$old"
```

`$old` 与 `$x` 都用动态 ORC release 构建；只测一份时去掉 `--baseline "$old"`。每轮相同的 4,096 拍，逐字节核对完整响应。两窗各 12 轮，轮换引擎与程序先后，第二窗反转题目顺序。每轮先新启 CLI，再新开 V1 会话，连续发两次相同请求；第二次必须复用计划，状态仍从头开始。各项时间单位纳秒：

- `cli.wall` 含启动、仿真、收包和退出；`cli.cpu` 是子进程的用户态和内核态 CPU 时间之和。
- `launch` 到建立 V1 管道为止。`first.wall` 与 `hot.wall` 从发送请求计到收齐回复，首次含剩余启动和计划构建。两个请求另列首字节、余下回包、子进程 CPU 和调度等待；`peak_kib` 是常驻进程累计峰值。
- 读文件、解码、执行、检查、编码和传输都在等待时间内；生成测试输入及宿主机对照不计入。不能据此推断纯执行速度或通用的引擎切换阈值。

[两窗原始样本](timings.json.gz)交错执行 `b9d77807`（`baseline`）和 `62e4a279`（`candidate`）。用 Rust 1.99.0、LLVM 21.1.8、CPU 10。首轮只测旧程序的样本仍可用 `git show fe9602e7:experiments/stage141ram/timings.json` 查阅；跨版本比较只用同窗数据。

候选缩短了两例的 ORC 常驻首次请求等待，降低了常驻峰值。调色表的 ORC 热等待中位数只减少了 0.037 和 0.127 ms；采样的单次 ORC CLI 等待反而增加了 0.115 和 0.270 ms。两窗内，候选两个例子的 ORC 热请求耗时和进程 CPU 时间仍高于同程序的解释器。短小存储电路优先用解释器；是否值得改用 ORC，应连同真实输入、比较和输出一起测。

## 区分执行、打包与用户等待

[不带计数器的进程内探针](../../examples/engine_reuse.rs)在每个进程内运行两次，命中计划仍从镜像重新初始化。两窗各 12 轮，每轮交错运行两例和两引擎。用同一批 4,096 拍完整输入，进程内核对每个沿前、沿后的独立预期，进程外另核两次输出的完整字节。

```sh
cargo build --release --locked --features llvm-orc --example engine_reuse
taskset -c 10 python3 -m experiments.stage141ram.kernel target/release/examples/engine_reuse target/ram-kernel.json
```

[内核样本](kernel.json.gz)对应 `ee587bd5`，环境与 CLI 相同。解压后每窗每例每引擎 12 项，时间为纳秒。ORC 的 `prepare_ns` 是一次性校验与打包。两次 `runs` 各自保存初始化、执行和采集、转换、检查、编码、写出的耗时；ORC 第二次重用已打包的输入，解释器每次按名称驱动。探针两次都把整批结果留在内存后才开始核对和编码；日常 CLI 为流式接口，不能从探针推算它的等待。
