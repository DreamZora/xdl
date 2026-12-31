# 6b · 逐事件仿真与复位

**6b 已完成，2026-12-24，xdl 0.3.0。** [事件解释器](../src/sim/events.rs)和[双格式 RTL](../src/rtl/clocks.rs)现已支持单模块多时钟。检查单一有效沿、同步复位的设计仍可直接使用 [6a 的 `--sim`](stage-6a.md)。

## 用显式时钟重放

```sh
cargo build --release --locked
target/release/xumi examples/clocks/level.xum --events examples/clocks/level.jsonl
target/release/xumi examples/clocks/level.xum --emit v
target/release/xumi examples/clocks/both.xum --emit sv --sim-rtl
```

`--events 文件` 读取 JSON Lines，`--events -` 从标准输入读取。每行描述一个观察时刻。同一行内的所有输入一起生效。相邻行只表示先后顺序，不含时间单位。下面是高电平透明锁存器的最小重放。

```sh
target/release/xumi examples/clocks/high.xum --events - <<'JSON'
{"inputs":{"gate":0,"d":1},"expect":{"q":null}}
{"inputs":{"gate":1,"d":1},"expect":{"q":1}}
{"inputs":{"gate":1,"d":0},"expect":{"q":0}}
{"inputs":{"gate":0,"d":0},"expect":{"q":0}}
{"inputs":{"gate":0,"d":1},"expect":{"q":0}}
JSON
```

- 每行 `inputs` 列出包括时钟在内的全部输入。只接受符合位宽的无符号十进制 JSON 整数。可省略 `expect`，提供时须列出所有输出。`null` 要求该输出含有未初始化位。未知与 0、1 都不相等。禁止重复键、缺项、额外端口、`before` 或输入 X/Z。与 `--sim`、`--emit`、`--sim-rtl`、`--no-source-comments`、`-o` 互斥。
- 成功时逐行输出 `{"after":{"q":null},"event":1}` 等记录。末行 `{"checked":5,"engine":"interpreter","events":5,"status":"ok"}` 中的 `checked` 只计带预期的行数。错误立即停止，退出非零，不输出成功汇总。输入错误报 `E_VECTOR`。首个失配报 `E_MISMATCH`，给出从 1 开始的事件号、信号、期望与实值、完整输入和输出驱动表达式的源位置。
- 第一行建立所有时钟的基线，已经为高或低都不制造边沿。异步断言和透明锁存从第一行就生效。之后按各域的边沿与复位计算动作。先在新输入与旧状态上求值，所有状态同时提交，再观察稳定输出。要观察沿前结果，单独送一行保留旧时钟电平的新输入。外部 RTL 对照也先稳定数据和复位，再改变时钟，避免测试台竞争。
- 同步复位优先于使能。直接异步复位一经断言即生效，撤销后下一个有效沿恢复采样。`async_sync` 每个有状态域单独计算释放沿数。在首个目的有效沿之前或当沿必须已断言过一次，否则报 `E_UNINITIALIZED`，避免依赖未初始化的释放链。只有组合驱动的域没有这条链。两个释放沿仍复位，第三沿才采样。`sync_level` 额外使用两级寄存器。
- 无复位和未触发复位的寄存器初始未知。[未知位掩码](../src/sim/unknown.rs)在切片、拼接、逻辑和选择中逐位传播，加减和大小比较遇未知操作数时结果未知。任一位未知则该输出整体显示为 `null`。当前不模拟高阻、传播延时或亚稳态，也不做物理时序检查。两钟同刻读旧值是数字仿真约定。
- 双沿同写可用 `--events` 或显式行为 RTL。普通 RTL 导出拒绝这类电路。对同一时钟的两个独立寄存器分别选上升沿和下降沿可以正常综合。锁存限单个独立块，尚不能与边沿块混用。

## 独立观察点

[手写事件表](../experiments/stage6b/cases.py)以输入列和输出列定义每个观察点，独立于 Rust、Python 前端和生成的 RTL。前七个设计来自[时钟样例](clocking.md)，共 132 次观察。另用两份直接异步复位设计和一份调换域及块顺序的 LevelBridge，合计 10 组、210 个事件。每个实现都应独立通过整份清单。

| 设计 | 要抓住的首个偏差 |
| --- | --- |
| rising、falling、both | 初始低电平不触发下降沿。使能关闭时复位仍在指定沿生效。把 rising 的 `enable ? d : sample` 改为 `enable ? !d : sample`，第 5 个事件须报 `q` 预期 1、实值 0 |
| high、low | 启动时若关闭则为未知，打开后即使门信号不变也要随数据更新，关闭后保持 |
| phases | 首行时钟已高，两路都未知。首个下降沿只初始化下降沿的状态 |
| level 和反序版 | 停钟断言、释放被打断、两域同时取样、目的沿间短脉冲漏采。两份源码每个观察点都要一致 |
| async_high、async_low | 高有效置 1 和低有效清 0，停钟也立即生效。解除后第一个有效沿即可采样 |

[LevelBridge 重放文件](../examples/clocks/level.jsonl)中，第 2 个事件目的时钟未动，`seen_out` 已经清零。第 8、10 个事件用于释放，第 12 个事件首次采到 1，第 14 个才可在输出见到 1。第 17 个事件两钟同时触发，源从 1 变 0，目的第一级仍取到 1。因此第 19 个事件仍输出 1，第 21 个才输出 0。第 43 个事件在释放途中重新断言，必须重新计满两沿。

## 验收命令与失败条件

在仓库根运行。独立轨迹自检只需 Python 3.10+。全流程要求本次构建的 Rust 二进制、Icarus Verilog 和 Yosys。

```sh
python3 -m unittest discover -s experiments/stage6b -t .
RUSTFLAGS="-C target-feature=+crt-static" cargo build --release --locked --target x86_64-unknown-linux-gnu
bin=target/x86_64-unknown-linux-gnu/release/xumi
env -i "$bin" examples/clocks/level.xum --events examples/clocks/level.jsonl
python3 -m experiments.stage6b --compiler "$bin" --json /tmp/xumi-6b.json
python3 -m experiments.stage6b.check_extra --compiler "$bin"
```

解释器和两种 RTL 都要逐事件核对每个输出，未知也要精确匹配。两种 RTL 先按各自语言模式单独解析，再带测试台运行。双沿同写默认导出必须报 `E_TARGET`，仅显式 `--sim-rtl` 后验证行为，排除在综合清单外。把目的域输出直接接到源域的 `held` 时，诊断须包含 `E_CDC`、`src` 和 `dst`。缺项、故障未被发现或工具失败均不能判为通过。

## 实测结果

编译器修订 `0c49232eab26`，Linux x86-64，Rust 1.93.1，Python 3.14.4，Icarus 12.0，Yosys 0.52。静态 PIE 为 2,532,992 字节，SHA-256 为 `cb531f6643ed433b5a65eab2e661c765faac0d50709a28bce15240fdae5e062a`。用 `readelf -l -d` 检查，无 `INTERP` 或 `NEEDED`。清空环境后仅凭二进制、源码及向量通过了 59 个 LevelBridge 事件。下面的独立回归使用同一静态文件。

| 路径 | [通过项](measurements/stage-6b-acceptance.csv) | 逐事件检查 | 额外检查 |
| --- | ---: | --- | --- |
| Rust 解释器 | 12/12 | 10 组、210 个事件，输入模式和带预期模式各跑一次 | 精确首错和非法直连 |
| SystemVerilog | 13/13 | 10 组、210 个事件 | 9 组综合、两类故障及双沿拒绝 |
| Verilog-2001 | 13/13 | 10 组、210 个事件 | 9 组综合、两类故障及双沿拒绝 |

三条路径均在故障设计第 5 个事件看到 `q=0`，期望为 1。解释器定位到 `input.xum:7:19`。非法直连在 `17:26` 报出 `held` 从 `src` 接入 `dst`。两种 RTL 分别单独解析，Icarus 重放后 Yosys 核对端口与状态单元。每个 LevelBridge 应有五位状态，分别为源寄存器、两级释放链和两级同步器。综合结构检查未覆盖布局布线或恢复与移除时间。

[补充重放](../experiments/stage6b/check_extra.py)将 6a 的同步向量拆成数据准备、有效沿和适用的非活动沿，分别使用上升、下降和双沿，组合配置只跑一次。仅向事件解释器发送输入。89 组共 26,718 个事件，其中 26,640 个有独立数值预期，全部相符。另 78 个首次复位前的准备时刻只核对事件号和输出端口，未计入数值通过数。

- Rust 的格式、Clippy 和 56 项测试通过。Python 语法、第五阶段、6a、6b、ORC 和代理重放单测分别为 113、15、18、7、8、5 项通过。Python 旧版时钟专项也已复查。
- [第五阶段](stage-5.md)的 52 项检查通过。双格式各 36 组、3,746 个共同样本和 190 个嵌套位宽样本通过。[6a](stage-6a.md)解释器通过相同的 3,746 个样本、65 位加法器的 50 个样本、3 个故障、190 个嵌套位宽样本与 1,188 个旧首稿样本。
- 独立 [LLVM ORC 实验](../experiments/orc/README.md)通过 9 个配置、930 个二态样本和 3 个故障。[七轮三档实测](../experiments/orc/MEASURE.md#6b-首轮结果)未达到自动切换条件。Rust 单文件工具不依赖 LLVM，ORC 尚未接入多域事件仿真。

[6c 主钟声明](stage-6c.md)已单独验收。仿真输入不生成时序约束。
