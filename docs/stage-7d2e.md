# 7d.2e　常驻编辑、结构化诊断与错误重放

**编辑器和 AI 可以用同一个 `xumi --session-v1` 进程反复构建、生成多份产物、从初态重放。** 在带两份时序约束的 Pair 工程中，连续 1,000 次编辑的结果与逐次启动新进程完全一致，端到端 P95 从 1.734 ms 降至 1.103 ms。主动捕获的 30 个首错均在空目录复现。实测对象为短轨迹编辑，长仿真吞吐和十组内核目标留给 [7d.2f](roadmap.md#7d2-解释器与编译路径)。

## 直接使用

从仓库根运行。第一条请求构建并重放 Blink，第二条复用执行计划并生成两种 RTL，第三条改成多文件项目，最后一条按显式时钟电平重放。

```sh
cargo build --release --locked
target/release/xumi --session-v1 <<'EOF'
{"version":1,"top":"examples/blink/next.xum","params":{"CLK_HZ":18,"BLINK_HZ":3},"sim":"examples/blink/short.jsonl"}
{"version":1,"top":"examples/blink/next.xum","params":{"CLK_HZ":18,"BLINK_HZ":3},"emit":["v","sv"],"sim":"examples/blink/short.jsonl"}
{"version":1,"top":"examples/hierarchy/Pair.xum","libs":["examples/hierarchy/Lane.xum","examples/counter/next.xum"],"timing":["examples/timing/Pair.xumt"],"params":{"W":8},"emit":["ir","signature","v","sv","timing"]}
{"version":1,"top":"examples/clocks/level.xum","events":"examples/clocks/level.jsonl"}
EOF
```

[会话实现](../src/session/v1.rs)从标准输入逐行读 UTF-8 JSON 对象。在一条请求结束时立即向标准输出写一行 JSON 并刷新。调用方可以一直保持输入打开，等待回复再编辑。单条失败后仍能继续，关闭输入时只要出现过失败，进程就以 1 退出。每条回复单独看 `ok`。原有 [`--session`](stage-7a.md) 固定顶层和文件清单的用法保持兼容。

### 请求字段

每行给出完整清单。省略的字段使用本表默认值。先保存全部文件再发送请求，等待回复再对同一工程写入。不同文件依次读取，未提供跨文件原子快照。

| 字段 | 含义 |
| --- | --- |
| `version`、`top` | 必填。整数 `1` 和顶层 Xumi 源文件路径 |
| `libs`、`timing` | 额外的源文件与外置约束路径数组，默认空。相对路径从进程工作目录解析。文件名保留在 RTL 来源和诊断中 |
| `params` | 默认空对象。Xumi 标识符映射到非负十进制 JSON 整数，支持超过 64 位的值。调用方须保留整数精度 |
| `emit` | 从 `ir`、`signature`、`v`、`sv`、`timing` 和后续新增的 [`map`](stage-rtl-map.md) 选择的数组，默认空。省略可只检查或只重放。两种 RTL 返回字符串，其余返回 JSON 对象。`timing` 是 [L0 源码约束检查](stage-7b.md)，STA 尚未运行 |
| `no_source_comments` | 默认 `false`。设置为 `true` 时需请求 `sv`、`v` 或 `map` 中至少一项 |
| `sim`、`events` | 至多一项。分别指定[单步样本](stage-6a.md)或[显式事件](stage-6b.md)的 JSONL 文件。省略则只构建。显式多时钟仍限单模块 |
| `engine` | [7d.3](stage-7d3.md) 增加的可选字段。指定激励时可选 `"interpreter"`（默认），仅 `sim` 可选 `"orc"`。`plan_reused` 按所请求的执行计划判断。错误包保留原引擎，复现 ORC 请求需要相应构建 |
| `capture`、`seed` | 默认关闭错误捕获。可用 `seed` 保存生成器的无符号 64 位种子。重放直接使用当时的激励和预期 |

未知字段、重复键、重复输入路径或输出目标、空路径、路径 `-` 以及类型不符均报 `E_REQUEST`。同一约束文件通过相对路径变体或符号链接重复指定也被拒绝，保证离线时一份约束只有一个来源。原 CLI 对相同规范路径仍只选一份。源文件和激励读取失败报 `E_IO`，时序文件读取失败报 `E_TIMING_FILE`。

### 响应与失效

- 成功回复含 `version`、`ok`、模块名 `top` 和 `artifacts`。`rebuilt`、`reused` 分别列出重建和复用的特化名，`timing_rebound` 表示是否重查绑定。`plan_reused` 表示本次重放前已有对应模式的执行计划。没有重放时该值为 `false`。
- 请求重放时，`trace` 为原 CLI 逐行结果组成的数组。成功时末项为汇总。遇到行错误只返回此前成功的观察值，不附成功汇总或旧产物。若在开始重放前失败，省略 `trace`。每个请求以独立的寄存器、时钟历史和未知位开始，单步样本仍须按电路要求提供复位。
- [工程缓存](../src/project.rs)只保留通过检查的构建。构建失败后可以回到前一次成功快照。构建成功而仿真失配时仍可复用已验证的硬件和[不可变计划](stage-7d2d.md)。只改激励时复用硬件和计划，只改约束时另查时序。修改叶模块会使相关特化和调用者失效，无关分支仍可复用。
- **默认回复会在内存中准备整份激励与已产生的轨迹。** 可用 [`stream_trace`](stage-16-session.md) 分段写出轨迹。 有界短测适合 V1。持续输入、超长轨迹或必须在下一拍前观察输出时，沿用流式 `--sim -`、`--events -`。完整长轨迹可按需选 [`--batch-size`](stage-7d2a.md)。

失败回复含 `version: 1`、`ok: false` 和 `diagnostic`。程序按 `code` 与结构字段分支，`message` 供人阅读。`primary` 和 `secondary` 表示主位置和关联位置，使用文件名、从 1 起的行列和不包含末端的 `end_column`。关联位置可为调用点、冲突声明或激励行。`instance` 是实例路径，`params` 给出可用的参数值。没有上下文时位置、实例或事件可为 `null`，参数可为空。文件读取失败以文件起点标记。[跨文件用例](../tests/error_context.rs)覆盖嵌套调用、未完成的实参、时序冲突与组合环。

`event` 按 `kind` 区分 `sample` 与 `event`，`index` 从 1 起。首次失配另给 `phase`、`signal`、`inputs`、`expected` 和 `actual`。单步按 `before` 再 `after` 检查，显式事件观察 `after`，未知输出保留 `null`。向量格式错误只给出可确定的类型和行号。

## 捕获并复现一个首错

下例刻意省略 Blink 短测所需的两个参数。默认 50 MHz 输入下，第 4 拍沿后 `led` 的预期为 1，实际为 0。前三条观察值仍在 `trace`，主位置指向 `next.xum:13:21`，次位置指向 `short.jsonl:4:1`。在下一条完整请求中加入 `"params":{"CLK_HZ":18,"BLINK_HZ":3}` 即可恢复。

```sh
python3 - <<'PY'
import json
from pathlib import Path
import subprocess

req = {"version": 1, "top": "examples/blink/next.xum",
       "sim": "examples/blink/short.jsonl", "capture": True, "seed": 42}
run = subprocess.run(["target/release/xumi", "--session-v1"],
                     input=json.dumps(req) + "\n", text=True, capture_output=True)
reply = json.loads(run.stdout)
assert run.returncode == 1 and reply["diagnostic"]["code"] == "E_MISMATCH"
print(reply["diagnostic"]["event"])
Path("target/blink.failure.json").write_text(json.dumps(reply["bundle"]))
PY
target/release/xumi --replay-bundle target/blink.failure.json
target/release/xumi --replay-bundle target/blink.failure.json --verify-files
```

只保存回复中的 `bundle` 对象。成功、无效请求和读取不完整的输入均不会生成包。CLI 不自动写出包。**包内含完整源文件、约束、路径、测试数据与预期，分享前请检查内容。**

[错误包](../src/session/v1/bundle.rs)记录协议版本、编译器版本、命令、请求、输入文件及各自的 SHA-256、清单摘要、首条诊断与成功前缀的摘要。摘要用于发现内容变化。编译器版本为 `xumi --version` 的字符串，同版本的不同构建仍需自行保留二进制或提交号。摘要不提供身份认证。

- 默认只使用包内快照重新构建，不执行包中的命令，不解压，不访问原工程。复现完整首诊断并核对成功 JSONL 前缀后返回 `ok: true`、`reproduced: true` 和原诊断，退出码为 0。此处成功意味着预期故障再次出现。
- 对可信包加 `--verify-files`，先按记录的路径对照当前工作目录里的文件。文件缺失、内容变化或包内文件摘要失配时返回 `E_STALE`。协议、版本、命令、清单、首错或前缀不符返回 `E_BUNDLE`。错误包本身不可读返回 `E_IO`。失败退出码为 1。

[独立测试](../tests/replay_bundle.rs)覆盖编译错误、沿前失配、显式时钟未知值与包内容变化。[连续捕获实验](../experiments/stage7d/check_bundles.py)另跑 150 次编辑。时序冲突、未定义名称、沿前失配、沿后失配和缺失模块各 6 次。30 个包均通过原工程核对和空目录独立重放。轮换改动源码、约束和激励后，30 次均检出过期依赖。删除磁盘上的源文件造成的 6 次读取错误没有完整快照，均未返回包。

## 编辑成本与内存

按[工程验收条件](roadmap-review.md#工程验收条件)，[长会话实验](../experiments/stage7d/long_session.py)每轮连续编辑 25 次。分别用两个目录保存相同内容，一边常驻，一边每次启动新的 `--session-v1`。两边每步交替先后。初始构建单列，从写入改动、关闭文件到收到并解析完整回复计时，含冷启动，不含预期生成、事后比较、读取内存和退出。未开启错误捕获。RSS 和 VmHWM 从常驻进程的 `/proc` 读取。

每步核对 IR、双 RTL 文本、源码位置、时序等价与目标实例、32～44 拍独立预期或首条诊断及成功前缀。分别预判冷热失效集合后，去掉缓存计数字段比较完整结果。首轮 [150 次](measurements/stage-7d2e/long-session.csv)与单独启动的 [1,000 次](measurements/stage-7d2e/long-repeat.csv)复测，初始构建和前 150 次编辑的输入、响应摘要也逐步一致。

| 编辑序列 | 次数 | 新进程 P50 / P95 µs | 常驻 P50 / P95 µs |
| --- | ---: | ---: | ---: |
| 首轮全部 | 150 | 1,550.4 / 1,661.2 | 847.9 / 1,097.2 |
| 复测全部 | 1,000 | 1,569.9 / 1,734.1 | 871.1 / 1,102.5 |
| 复测中硬件重建成功 | 320 | 1,606.8 / 1,761.2 | 969.4 / 1,153.0 |
| 复测中计划复用成功 | 440 | 1,586.6 / 1,723.0 | 863.4 / 1,019.9 |
| 复测中构建或文件错误 | 160 | 551.8 / 672.1 | 165.1 / 245.5 |
| 复测中重放首错 | 80 | 1,079.6 / 1,142.6 | 427.6 / 495.6 |

- 参数 W 从 4 改成 8 保留原先宽支路已有的两份 W=8 特化。注释移动、叶文件改名和叶逻辑变更会重建相关五份定义，另加的 Invert 分支仍复用。删除再恢复、增删依赖、只改预算与实例目标、制造冲突再修复均命中预判。沿前或沿后故意连错两拍，均只报告第 4 拍的首错。
- 两轮 P95 分别下降 34.0% 和 36.4%。每轮在同一进程连续进行，RSS 从 3,124 KiB 分别增至 3,400 和 3,424 KiB，峰值与末值相同。复测第 100、500、1,000 次后为 3,388、3,416、3,424 KiB。后半段增量 8 KiB，不能据此给任意工程或任意长度的轨迹设内存上限。
- 结果包含启动、读写、编译、编码、传输和调用方解码，无法单独归因于计划复用。当前仍按名称读取激励。预绑定输入端口的对照实验留作备选优化，需要保留缺失、越界、额外端口和首错顺序检查。

## 旧入口与交付校验

基线 `b5d739f36023`，首版 `e91e22d59eba`，最终候选 `cbf390b34b09`。Linux x86-64、Ryzen 9 7945HX、逻辑 CPU 13、Rust 1.93.1、Python 3.14.4。各版本均从独立 Git 归档重建静态程序，逐字节匹配对应测量文件。最终二进制从 3,235,920 增至 3,580,664 字节，增加 10.7%。只复制 `xumi`，清空环境后仍能捕获、独立重放、核对当前文件并在同一会话恢复。

- [修复前](measurements/stage-7d2e/before.csv) 1,010 对中，Blink 从故障输入到首错的 P95 从 28.994 增至 35.767 µs，增幅 23.4%，超过基线波动带 9.6%。原流式入口也创建了事件 JSON 并复制参数。[修复](../src/vectors.rs)在编译期只为 V1 打开这两项，逐拍检查和文本消息不变。
- 最终版[首次 101 对](measurements/stage-7d2e/interactive.csv)有 6/12 项超限。[扩大至 1,010 对](measurements/stage-7d2e/interactive-repeat.csv)后为 0/12。Blink 同项从 24.726 到 25.688 µs，增幅 3.9%。启动至首条从 453.030 到 476.003 µs，接近阈值，继续跟踪。按未舍入值与 `max(5%, 3 × MAD / P50)` 比较。复测按同轮旧版计算，采集间的负载差异会影响绝对值。曾有两条测量任务同时绑定 CPU 13，丢弃重叠试跑，重新串行采集全套候选数据。
- [旧编译会话](measurements/stage-7d2e/edits-paired.csv)六组各 404 轮、每轮五种编辑，冷热 P95 共 60 项均未超限。[完整传输](measurements/stage-7d2e/transport.csv)十组各 7 轮核对逐条与批量输出。默认模式相对旧版的配对中位变化，管道为 -9.8%～+4.0%，文件为 -7.3%～+3.3%。
- [会话协议测试](../tests/session_v1.rs)验证持续输入、非法请求后恢复、宽整数、一条请求导出多目标、初值与时钟历史隔离。Rust 默认和 `profile-replay` 各通过 193 项，Python 通过 294 项。第五阶段至 7c、Rig、Pipe、仲裁、本地端点、RV32 部件及乘加均复跑，包含双 RTL 和相应综合网表。22 个位宽配置在单步、显式事件与双 RTL 各核对 1,002 条，进位故障均命中第 14 条。89 组显式时钟共 26,718 个事件，其中 26,640 条有独立数值预期，另 78 个初始观察点只做输出一致性核对。

[复现命令与归档检查](../experiments/stage7d/README.md#7d2e-常驻编辑与重放)包含隔离构建、错误包验证和两轮逐步对照。该阶段没有变更 HDL 语法、时钟语义或仿真引擎，也未重测 Icarus、Verilator 的吞吐。
