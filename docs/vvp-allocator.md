# N4b 的本地四态回放对照

本次在同一份 Icarus Verilog v12 源码上只改变通用事件的存储分配，验证绕开 `generic_event_heap` 后能否按原判据回放。沿用[发行版的冻结程序、测试台和五个 VPI 插件](vvp-review.md)，原始失败记录和默认运行时都保留。

**两版本机运行时都通过了完整的 10,746 拍四态回放。** [实测记录](../experiments/vvp_allocator/results.json)使用同一个编译程序 `530cad7e5901` 和激励 `59ea125674c9`（SHA-256 前缀），与[发行版的增强留存](../experiments/vvp_review/results.json)完全一致。两次均收到唯一的 `PASS 10746`，共用测试台每次运行检查 21,491 个观察点。两次进程采样到的栈软限额均为 8 MiB，最大栈映射均为 136 KiB。

| 运行时 | 程序摘要前缀 | 通用事件池符号 | 容量（槽） | 执行的通用事件 |
| --- | --- | --- | ---: | ---: |
| 同源对照 | `7b7086562cf8` | 存在 | 40,960 | 95,872,728 |
| 单独分配 | `59f267beee00` | 无 | 0 | 95,872,728 |

`vvp/main.cc` 中 `-v` 的 `other events` 读取 `count_gen_events`。该计数器由 `generic_event_s::run_run` 增加，证明确实执行了通用事件。两版还记录到相同的 32,239 个时间步、47,490 次线程调度和 340,881 次赋值事件。容量是运行时为这个池取得的总槽数，不能用来推算同时在途事件的峰值。

## 修改范围

[事前约定](../experiments/vvp_allocator/protocol.md)固定输入、拒绝条件和作用范围。[构建入口](../experiments/vvp_allocator/build.py)只接受已核过摘要的本地 `iverilog-12_0` 上游源码压缩包。在新目录展开，检查 `vvp/schedule.cc` 的摘要，用 GCC/G++ 15.2.0、`-O2 -g0` 构建未改动的对照。v12 的 `configure.ac` 没有单独关闭通用事件池的选项。`--with-valgrind` 会保留 `slab_t` 分配，仅增设跟踪及清理。

第二次构建复用同一工作树，在 `generic_event_s` 的成对操作符里分别调用全局 `::operator new(size)` 与 `::operator delete(ptr)`。移除该池的静态实例与清理钩子，池容量统计返回零。仅重编译调度器并重新链接，保留事件执行计数、其余事件池、四态运算、时序、测试台和插件。用 `nm -C` 检查调度器目标文件中的 `generic_event_heap` 符号。没有安装、替换系统工具或分发第三方源码和程序。

## 判据与限制

- [运行入口](../experiments/vvp_allocator/replay.py)给两个运行时各自的工作目录，软栈限额 8 MiB，使用相同的 `-v sim` 参数。验证冻结清单、实际读取的副本、可执行文件和绝对路径 VPI 文件的摘要。每次检查退出状态、信号、诊断和完整结束标记，保留调度计数。进程并行执行，未衡量加速比。
- 冻结的中断重试工程包含 9,722 拍固件和 1,024 拍扫描。逐次观察 174 个输出、1,694 位。除首次复位前的无定义状态，核对每拍沿前沿后。另在副本翻转第 1 拍沿后期望的最低位。测试台的拼接末项为 `d_rlast`，按完整的两个 1,694 位向量定位差异，避免把零退出码当成通过。两版都返回零并报告第 1 拍沿后期望 1、实际 0，两条故障记录均按预期检出。
- [独立四态例](../experiments/vvp_allocator/four.v)通过两驱动线验证冲突、撤销驱动、未知载荷或未知使能及恢复。检查总线和沿后采样值。另用 `+swap` 故意互换采样报告的 X 与 Z，保留原始总线值。正常时两列各为 `0 1 x z x x 0 z`，反例在第 3 次采样时总线为 X、采样报告为 Z，两版均检出。
- 这两份本地程序与发行版工具的编译配置可能不同。只在这对同源构建之间隔离通用事件池的差别。普通分配也会改变内存布局，成功运行不能定位历史上第一次异常写入、证明没有其他内存问题或承诺不再崩溃。其他事件池没有改动。

## 从仓库根复测

需 Linux 与 procfs、Python 3.12 以上、GNU Make、Autoconf、GCC/G++、Flex、Bison、Binutils、匹配的 Icarus 工具与 VPI 依赖。使用[原冻结流程](vvp-review.md#复测命令)生成可信的输入。另提供本地上游 v12 源码包，SHA-256 为 `a68cb1ef7c017ef090ebedb2bc3e39ef90ecc70a3400afb4aa94303bc3beaa7d`。命令不下载依赖。工作目录必须是新路径，例如下方的 `target/vvp-allocator/recheck`。

```sh
python3 -m unittest discover -s experiments/vvp_allocator -t .
python3 -m experiments.vvp_allocator --source target/extend/vvp/orig.tar.gz \
  --frozen target/vvp-review/frozen --work target/vvp-allocator/recheck
```

首条命令只验收本仓库的归档。第二条在本机产生 `control`、`ordinary`、构建日志、八次运行的记录及 `results.json`。程序或模块可能含本地绝对路径，重建时以该次冻结清单为准，两版必须使用同一个编译程序。
