# 6a · 单模块二态解释仿真

## 从五拍 Blink 开始

在仓库根目录构建 Rust 版。用 [Blink](../examples/blink/next.xum) 和 [短测向量](../examples/blink/short.jsonl) 验证第三个非复位上升沿翻转、下一拍同步复位清零。

```sh
cargo build --locked --release
target/release/xumi examples/blink/next.xum -P CLK_HZ=18 -P BLINK_HZ=3 --sim examples/blink/short.jsonl
```

每个输入行对应一个组合样本或一个有效沿。时钟由域声明确定，向量提供该沿之前稳定的全部非时钟输入。状态电路第一拍须有效复位。第一拍没有可观察的旧值，此后每拍以本次输入和旧状态计算沿前结果，所有寄存器同时更新，再用同一输入计算沿后结果。复位优先于更新。以上只支持单模块、组合或单时钟单沿、同步复位的二态子集。

## 输入、输出和错误

- `--sim 路径` 读取 JSON Lines，`--sim -` 从标准输入读取。与 `--emit`、`--no-source-comments`、`-o` 互斥。每行必须有 `inputs`。可加 `expect` 比较组合或沿后输出，可加 `before` 比较沿前输出。每个对象都按名字提供该方向的全部端口。数值为非负十进制 JSON 整数，必须适合相应位宽。组合电路和首次复位不接受 `before`。
- 每个成功样本在标准输出产生一行 `{"sample":1,"before":null,"after":{"led":0}}` 这样的记录。首次复位前和组合电路的 `before` 为 `null`。结束行形如 `{"engine":"interpreter","status":"ok","samples":5,"checked":5}`，`checked` 只统计带 `expect` 的行数。自动验收还需检查退出码、清单和实际每一项输出。
- 将上面命令中的 CLK_HZ 改成 12，预期第 3 项的 `led` 沿后实际为 1，向量要求 0。首次差异须报告 `E_MISMATCH`、从 1 开始计数的样本号、采样时刻、信号、期望与实值、本次输入以及输出驱动表达式的 Xumi 源位置。先比较沿前，再比较沿后。出错立即停止，退出非零，无成功汇总。
- 空文件、重复键、缺项、未知端口、越界、X 或 Z 报 `E_VECTOR`。未复位就要求状态报 `E_UNINITIALIZED`。超出能力的硬件必须拒绝。多域、显式时钟、锁存与异步事件使用 [6b 的 `--events`](stage-6b.md)。

## 验收依据

1. 冻结 [共同向量](../experiments/syntax/suite.py) 并直接执行指定候选二进制。解释器、SV 和 V 各验证 14 个 `next` 电路的 36 组、3,746 个样本。仅用二进制、源码和向量就能跑短测。独立 RTL 复查仍使用 Icarus 与 Yosys。
2. [第五阶段](stage-5.md#用错误验证测试本身)额外的 65 位加法器 50 个样本单列。丢进位、缩短分频和 FIFO 错误握手须在同一信号和同一观测点首次失败。另测超过主机字宽的回绕、异步与多域拒绝、旧值同时采样及未知状态。
3. 分别测量保存到首个正确结果、首条错误和短轨迹完成的等待时间。记录编译器身份、激励、采样边界与统计范围。解释器不启动外部进程。

## 实测结果

**6a 已完成，编译器版本 0.2.0，修订 `038e2814946b`。** [解释器](../src/sim.rs)直接读取前端检查后的图，创建运行实例时解析引用。表达式值、输入和寄存器各有独立位置，`next` 的引用指向本拍旧值。不同解释器实例可复用同一份图，各自保存状态。数据使用无符号大整数，每步按节点位宽运算。解释器将单个表达式的宽度限制为 1,048,576 位，超出报 `E_TARGET`，防止单次回绕减法意外分配过大的数值。

在 Linux x86-64 上，普通 release 和静态版的[逐项结果](measurements/stage-6a-acceptance.csv)相同。两次运行分别只传输入和附加期望，外层验证器都从头核对真实输出。下表的样本数只计一遍。

| 检查 | 实跑结果 |
| --- | --- |
| 14 种共同电路 | 解释器及两种 RTL 各 36 组、3,746 项通过。解释器另检查 3,256 个有效沿前输出，其中 1,146 个有独立握手预期，其余为仅取决于寄存器的输出，用上一拍沿后值核对 |
| 65 位加法器 | 三条路径各 50 项通过。独立验证最高进位，附加 257 位下溢、回绕和拼接单测 |
| 故障注入 | 三条路径均在第 19 项 `carry`、第 5 项 `led`、第 7 项沿前 `ready_in` 首次失配。解释器指向对应输出驱动表达式，分别为 9:19、13:21、21:26。该位置是可观察结果的来源，根因可能在上游 |
| 额外回归 | 第五阶段 52 项通过。嵌套位宽 190 项在解释器和两种 RTL 通过。三份[旧代理首稿](agent-trials.md)共 1,188 个样本用纯输入重放通过 |
| 运行依赖 | 静态 PIE 为 2,388,360 字节，ELF 无 NEEDED 或 INTERP 项。复制二进制、Blink 和短测向量到空目录，清空环境变量，五拍通过。另在候选进程 PATH 为空时逐组验证完整清单 |

[命令行](../src/vectors.rs)按输出声明顺序报告同一相位的首个差异。验证器检查失败前的所有记录、退出码 1、错误位置、采样点、信号、期望、实值和输入。故障输出缺一拍、只打印成功、进程异常退出或超时都不能通过。遇到两态无法表达的值不会静默补零。

另见[六题 AI 生成与修复实验](agent-trials.md#6a-新增六题与两组反馈)。两组共 12 份首稿和一次反馈修复，使用两条验收路径交叉重放。

### 如何重放

Rust 和 Cargo 1.93.1，Python 3.14.4，Icarus 和 vvp 12.0，Yosys 0.52。外部工具用于独立验收。普通 release 的 SHA-256 为 `c47f813877919e97858896fa9fcaba92ade3c1aaecc0a482d877410ba090b100`，下方实测的静态版为 `8239abdd6f57d053829cfd3cffa25996acf2ad0ee6a8ced8c42dfdf9b51af863`。

```sh
cargo test --locked
RUSTFLAGS="-C target-feature=+crt-static" cargo build --release --locked --target x86_64-unknown-linux-gnu
bin=target/x86_64-unknown-linux-gnu/release/xumi
python3 -m unittest discover -s experiments/stage6a -t .
python3 -m experiments.stage6a --compiler "$bin" --json target/6a.json
python3 -m experiments.stage6a.check_extra --compiler "$bin"
python3 -m experiments.stage5 --compiler "$bin"
python3 -m experiments.stage5.check_extra --compiler "$bin"
```

### 从编辑到短测结果

[配对测量程序](../experiments/stage6a/measure.py)使用默认 8 位 Fifo2。每轮打乱四种场景及每对的执行顺序，种子 42。每条路径以同一静态编译器、空工作目录和新进程运行，测试台和向量预先准备。计时从源码写完开始，包含启动、读取、编译、执行和独立核对，截止到本次任务完成。首个有效结果用仅含复位和首次入队的两拍任务测量。故障任务输入 192 拍，在错误处提前结束。

| 场景 | 解释器 P50 / P95，ms | SV + Icarus P50 / P95，ms |
| --- | ---: | ---: |
| 首次入队，2 拍 | 1.792 / 2.133 | 12.103 / 14.858 |
| 填满两槽，3 拍 | 1.792 / 2.079 | 11.793 / 14.726 |
| 完整 192 拍 | 5.685 / 6.621 | 12.419 / 15.487 |
| 第 7 拍沿前发现错误 | 1.898 / 2.225 | 12.210 / 15.161 |

```sh
taskset -c 13 python3 -m experiments.stage6a.measure --compiler "$bin" --rounds 101 --csv target/pairs.csv
```

[404 对逐轮记录](measurements/stage-6a-pairs.csv)来自 Ryzen 9 7945HX，绑定逻辑 CPU 13。每组 101 对，P95 取排序后的第 96 项。解释器路径包含 JSON 输入输出及 Python 逐条复核，SV 路径包含 RTL 导出、Icarus 编译与测试台对照。未计综合、LLM 作答和增量缓存。结果适用于该短测流程，尚不能推算长回归、其他电路或多时钟仿真吞吐量。
