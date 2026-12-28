# 第 74 阶段　单工程性能判据

按[路线图](../../docs/roadmap.md#每阶段怎样决定继续)复核 F18、F24、F27。编辑循环和规模边界另测。这里固定单工程、默认解释器、同一台 Linux 主机和一个 CPU。选取以下输入后才定位与尝试修改。

- 沿用 [7d](../stage7d/cases.py) 两套十组的**完整**独立激励和预期，包括有定义的沿前值，校验冻结摘要。另取[四个系统](../stage74systems/README.md)从初态起各 2,048 行，R8 按显式事件，其余用隐式沿。记录每个来源、镜像和激励的内容摘要。运行间两版使用同一份文件。
- 每次重放保留完整输出。检查输入携带独立预期，CLI 必须成功结束，逐项核对样本、完成标记与引擎。V1 先从空会话跑一行再换成长轨迹，核对已命中计划、从初态重放和完整轨迹。另注入首行错误，要求两版首差一致。已解码输入由同版 Rust 探针运行，单列执行、检查和编码。显式事件按原时钟顺序，不展开为隐式沿。未支持的模式不计入收益。
- 新进程以启动到收完完整输出为界，V1 从写请求到读完响应。打包路径单列输入解析、计划、初态、执行和核对。对临时源码副本的分析插桩分列源解析、特化、硬件图收尾，以无插桩程序裁决端到端性能。诊断与首个正确结果另由编辑序列从保存起计时。
- 用同一二进制逐一生成 SV、Verilog、字级与门级 RTLIL，按当前源码核对两份 RTL 和全部四份输出的映射与文件。每步记录进程耗时、峰值 RSS 和文件字节数。两版每一产物应逐字节相等。另在固定 SG13G2 电路上复测单元面积和三角时序，硬件结论只覆盖实际映射配置。
- 正式配对每组至少七轮，基线和候选按轮次正反交错，另跑同机重复基线估计波动。保留逐轮数据，中位数用排序中点，P95 取向上整秩。短跑只用于定位。收益必须高于同机基线波动，核对错误、重复性、尾延迟和资源回归。先保持解释器默认，ORC 若要改选择须另过 [7d.4](../../docs/stage-7d4.md#测量与判定) 的两轮相邻档判据。
- 负例应拒绝错预期、缺或多行、错引擎、遗漏一轮、错误摘要、错误计划复用和被修改的产物。每版外部检查强度相同。正式结果同时保留未执行与不稳定项。

入口为 `python3 -m experiments.stage74 --compiler "$old" --candidate "$new" --cpu 13 --out "$fresh_dir"`。同时传入两份对应的探针，用 `--check` 复核归档。未传候选的单次测量仅供定位。

## 试验边界与配对

[试验补丁](trial.patch)只在预览版源码副本上构建。核对实际 RTLIL 文件时，尝试用完整重建的 `netmap` 逐字节核对规范格式。仍检查嵌套深度、选项和实际文件。任何不一致或生成失败继续走原有严格解析，包括检查重复键、非规范格式和旧映射定位。这个候选可能在旧图或格式变更时多做一次完整重建。另核对这些退路的时间和诊断，不凭正常输入决定采用。

每一轮将预览、候选和重复预览三份测量轮换，六轮遍历所有次序。七轮分别报告 P50、P95（七轮时即最大值），并按每轮候选相对预览的百分比取中位数，重复预览的相对偏差绝对值中位数作为波动参考。每组只绑定一个逻辑 CPU，可以用 `--cpu 11,12,13,14` 把不同组分给不同物理核。并行运行其他负载仍会影响时钟和尾延迟。

新进程测量包含 GNU time 启动和采集峰值的成本，V1 峰值采用 Linux VmHWM。双 RTL 用两次输出、map 和一次核对的进程时间之和。四份输出用四次输出、netmap 和一次核对之和，不计额外生成的双 RTL map。单独报告两个核对步骤。各路径的文件摘要检查和实验记录写入均在计时外。打包输入以探针的 kernel_ns 为准，探针内的批量编码与 CLI 流式编码不同。

## 从仓库根复测

使用 Python 3.11+、Rust 1.99、GNU time、Linux、Yosys 0.52、OpenSTA 2.0.17 和 [67d 三角 Liberty](../../docs/stage-67area.md#从仓库根复测)。从源码树构建两个对应的探针，两个正式 CLI 均从各自的交付包取出。替换为试验补丁时，从 `508d14f1` 另取源码副本，在副本应用 `trial.patch`。在其根目录使用 `RUSTFLAGS="-C target-feature=+crt-static --remap-path-prefix=$PWD=." cargo build --release --locked --bin xdl --target x86_64-unknown-linux-gnu -j4`。测量对象为 `target/x86_64-unknown-linux-gnu/release/xdl`。

```sh
python3 -m unittest discover -s experiments/stage74 -t .
python3 -m experiments.stage74probe --srcdir "$base_src" --out "$work/base"
python3 -m experiments.stage74probe --srcdir "$trial_src" --out "$work/test"
sh experiments/stage74/recheck.sh "$base" "$work/base/release/examples/stage74" \
    "$trial" "$work/test/release/examples/stage74" "$work/results"
python3 -m experiments.stage74 --check "$work/results/runs"
```

设置 `REPLAY_CPUS` 为一组逗号分隔的可用逻辑核，`MAP_CPU` 和 `EDIT_CPU` 各用一个核。三者默认分别为 11～14、7 和 9。脚本依次复跑两个程序的完整工程、探针、三角时序、映射、主测、编辑与同版重复。首次采集各任务独立执行，有其他任务同机运行。报告按实际二进制摘要比对。归档的 `runs.json.gz` 记录原始配对和文件摘要，`summary.json` 各项按 P50、P95 排列，`support.json.gz` 含硬件、全轨迹和故障对照。映射中的绝对来源路径会随运行位置改变，逐字节对比只在同一次运行内进行。

正式核验要求支持材料齐全。换版本时逐份检查时序报告里的 XDL 版本和摘要应等于实际参测程序，其余字段仍须与 67d 全部相等。给 `--check` 另传 `--compiler "$base" --candidate "$trial"` 可离线核对两程序摘要。

## 77 高负载定向复测

正式候选首轮与其他测试并发，R8 探针内核、R6c 四输出时间变化超过当轮同版波动。保留首轮全部数据。在同一套程序、输入和顺序下另测这两处，七轮各运行预览、候选和重复预览，分别记录从启动到退出经过的时间和子进程实际使用的用户、系统 CPU 时间。后者用 Linux `getrusage(RUSAGE_CHILDREN)` 前后差值，测量进程串行启动单个子进程，不在这一层启动外部包装程序。

- R8 测完整 2,048 事件的 CLI 和预解码探针，核对所有引脚、汇总行与探针 12 项。CPU 时间覆盖整个进程，不能用它代替探针内部的 `kernel_ns`。
- R6c 测两版各自生成且逐字节相同的已保存四份输出与映射，重跑最耗时的四文件核对。单步不能代表全部交付。
- 两项均只用来判断首轮现象是否可重复。按配对中位数、额外同版重复与 P95 对照。时间差还包含进程启动、传输、阻塞、CPU 频率变化和同机任务影响，不能据此断定单一原因。原全套数据不替换。

在完成主测的同一工作区另执行以下命令。`probe` 和 `other` 是用上述探针命令构建的两个二进制路径。运行结束后将 `process.json` 与此次 `runs.json.gz` 放在同一归档目录，`--check` 会验证两组程序摘要和分位数。

```sh
python3 -m experiments.stage74.process --compiler "$base" --probe "$probe" \
  --candidate "$rc" --candidate-probe "$other" --cpu 5 --out "$work/process.json"
```

### 首轮异常的统一复查

逐工程检查新进程、常驻、内核、双 RTL 和四输出五个耗时指标，凡候选变慢且配对变化中位数超过同轮重复基线偏差的全部复测。首轮共 6 项，涉及 UART 内核、Pipe 新进程、R6c 四输出、N4b 双 RTL、R8 常驻和内核。使用相同配对顺序与输入，单 CPU 串行运行每个受影响工作负载七轮。每组只运行到对应指标的最晚步骤。重测保留首轮及同版重复值。仅在复测同方向超过波动时登记为重复出现的风险，仍不能据两轮推断具体代码原因。

使用本仓库已归档的 RC1 两份程序与对应探针复测。复查命令读取 `rc/summary.json` 选择首轮超出波动的变慢项，核对工具和输入摘要，结果另写新文件。将其放入相同首轮数据的复核副本并命名为 `focus.json.gz`，使用 `--check` 验证。

```sh
python3 -m experiments.stage74.focus --compiler "$base" --probe "$probe" \
    --candidate "$rc" --candidate-probe "$other" --cpu 10 --out "$work/focus.json.gz"
```

### N4b 双 RTL 与 R8 V1 的 CPU 对照

首轮及定向复查均越过同版波动的四项里，R6c 四份核对与 R8 执行已单独量过进程 CPU 时间。另两项沿用相同顺序与输入，单颗逻辑 CPU 七轮交错。N4b 分量分别为两份 RTL 输出、生成来源映射和核对，核查两版全部文件。R8 先跑一行建立计划，再发 2,048 个事件，用 Linux 进程 CPU 时钟对齐长请求，核查完整结果与计划命中。比较进程 CPU 时间和经过时间的配对变化与同版波动，保留所有已见异常。

```sh
python3 -m experiments.stage74.pair --compiler "$base" --candidate "$rc" \
    --cpu 10 --out "$work/pair.json"
```

N4b 每个进程用子进程资源记账，再逐轮合计四步时间。R8 取 Linux `clock_getcpuclockid` 返回的子进程时钟，起止包围长请求及回复的完整性检查。经过时间只计到读完回复，未向子进程发送其他请求。该试验不创建供应商绑定，不测外部 STA 或仿真器。
