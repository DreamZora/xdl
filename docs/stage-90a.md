# 90a　编辑器按包解析目录

[F51](language-feedback.md#f51-编辑器遗漏工程库根) 的修复从[单工程](stage-81editor.md)扩到普通源码多包工程。改动限外置 Python 工具，静态程序沿用 [RC2](stage-83.md)。

## 相同的库名由谁选择

- [编辑器](../xumi_tools/editor/diagnostics.py)按各自清单跟踪索引、成员和仅在内存中的候选。命令行补充的精确绑定只对根工程生效，不隐式搜索源码旁的目录。
- 先用无实例的临时顶层分别检查不同包的导入。只把本包可用的精确键和目录交给 Rust 解析。检查未声明根的包，避免链接时借用其他包的选择。
- 收集 V1 返回的实际绑定。同键同索引可以链接，异源即使字节相同也报 `E_LIBRARY`，高亮原始拼写。整机只合并确认的精确映射。复查私有镜像时再按各依赖子树传递绑定。
- 诊断允许在内存中试改锁定的叶模块。改名预览仍要核对原锁。没有扩大扩展包、符号链接、文件监视或物理仿真支持。修改清单仍需重新打开工程。

## 从仓库根复核

使用 Python 3.14 和解包的静态程序。测试使用临时工作区，不改示例中的锁、源码或镜像。

```sh
set -eu
export XDL_EDITOR_COMPILER="$PWD/target/p83build/one/dist/kit/xdl"
for group in editor stage31editor stage52editor stage47e stage81editor stage90editor; do
    python3 -m unittest discover -s "experiments/$group" -t .
done
```

[PipeAdd](../experiments/stage90editor/test_packages.py) 的 8 项包括合法精确与目录绑定的双 RTL 同一性、全目录、跨包借根、同键异源、局部精确覆盖、内存冲突、定义跳转和锁保护。[Capture](../experiments/stage90editor/test_capture.py) 的 3 项检查坏 ROM、兄弟目录和私有镜像，关闭后复核带锁构建。使用相同程序，原版编辑器在这 11 项均失败，其中部分在第一条误诊就停止。修复 `d84a8059` 后补查 `import basic . ops`，原先只标到第 16 列，按原文修正至第 18 列（LSP 从零计列，右端不含）。修订 `68ca2b9d` 通过全部 11 项。

## 86a 的真实编辑器测量

[测量器](../experiments/stage90editor/latency.py)复用同一 LSP 服务，实际编译器检查仍逐次启动。打开 Capture 顶层、比较器叶模块和私有镜像，连续 101 轮，每轮依次引入未知标识符、恢复、引入坏镜像字、恢复。每次从发送内存修改开始，到收到三个文件对应版本的诊断并核对错误码、实例或全部清空为止。排除服务启动、磁盘保存、RTL 交付和仿真。行为另由[独立工程](stage-86projects.md)验证。

| 任务 | P50 毫秒 | P95 毫秒 |
| --- | ---: | ---: |
| 叶模块首错 | 8.819 | 11.459 |
| 叶模块修复 | 10.876 | 13.702 |
| 私有镜像首错 | 8.772 | 11.062 |
| 私有镜像修复 | 10.870 | 13.875 |

[原始记录](../experiments/stage90editor/baseline.json)固定逻辑 CPU 12，开始和结束时一分钟负载为 7.71 和 7.41。服务自身 VmHWM 为 26,896 KiB，不含编译子进程。此处仅测一个版本、一个任务和一个窗口，不能判断性能变化。建议 90b 先分离进程启动和检查成本，再比较保留 V1 进程是否有收益。需保留未保存编辑、独立作用域、故障后新进程恢复和首次正确结果。

```sh
python3 -m experiments.stage90editor.latency target/p83build/one/dist/kit/xdl target/editor-new.json --cpu 12
```

## 合并后的全仓回归

三个干净副本均使用 Python 3.14.4 与同一份 RC2 静态程序。参见[六组执行摘要](../experiments/stage90editor/regression.json)。每次记录源码修订、程序摘要和全部测试模块名排序后每行一个的 SHA-256。

- `a7ed81c1` 首次未加载 EDA 工具与库路径，5 项失败、1 项执行错误、64 项跳过。资源综合找不到 Yosys，计为不完整。
- 按[原系统环境](../experiments/stage77/README.md)启用 Icarus、Yosys 0.52、OpenSTA 2.0.17 与 SG13G2 三角库后，另一个副本的 2,914 项全部通过。
- `4d8257c6` 包含新增[参数化有效位对照](stage-80select.md#参数化库补验)。716 个测试模块、2,915 项均通过，无跳过。RC2 归档六组联合复核和 88a 隔离试验复算也通过，后者仍报告六项噪声风险。

复测时在干净副本准备相同的工具和库路径，把已验证的静态程序复制到 `target/release/xumi`，运行 `python3 -m experiments.stage34 --compiler "$PWD/target/release/xumi" --jobs 6`，再运行 `python3 -m experiments.stage83 --check` 及 `python3 -m experiments.stage88map.review`。这里的全仓回归指 Python 实验测试，未重新签收发行包或扩大物理时序覆盖。
