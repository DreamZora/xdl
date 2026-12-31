# 保持导入不变的实际调用

[直接候选](../README.md)冻结于 `c8ac4ade`。沿用[上一轮](../../stage80second/README.md)两个公开工程的独立输入、判断和三种接法。仍导入 `std.coding`，原库与试验库都只给一个根，不改调用者和引脚。

- 先重建 RC2 原库的来源映射，要求与原归档逐字节一致。只替换临时目录中的库，拒绝旧映射。新图中每个 XMux 或 XOneHotDecode 应直接拥有一个按 N 特化的私有 XIndexValid，原有数据、译码和工程层次均保留。核对实际库文件、特化和全图最宽节点。切回后原映射及四份交付物应恢复，试验映射须被拒绝。
- 新版独立执行静态解释器和同修订 ORC。Lane32 沿用 320 组字节、使能与对齐判断，Cordic 沿用 5,245 拍旋转、忙时保持请求与复位中止。SV、Verilog、字级、直接门级各在通用综合前后对照每个引脚。要求通过完整轨迹，状态位分别为 0、74。逐项列出单元数、组合深度、实例数量与中间位宽的变化。错算、漏项、引入状态、切回失败均阻断。
- 显式写法、原库和上一轮包装版的硬件数据从原归档读取，避免重复计算。此次工程不消费 valid，不代替任意下标的精度或非法编码核验。错接和独立任务另列。工程锁另测相同六个调用点的旧锁拒绝、显式迁移和回退。

## 从仓库根复测

从 Git 提交 `20ebcc06` 读取第二轮实测结果和原锁。RC2 工具身份按[原始双构建凭据](../../stage80select/README.md)核对。带锁与无锁工程共用[冻结的 CordicShift](../../stage80second/__init__.py)，不读取现行 DSP 示例。

按[双构建说明](../../stage83build/README.md)准备 RC2 的静态包和同修订 ORC。使用 Python 3.14、LLVM 21、Yosys 0.52、Icarus 12.0。下列命令只执行候选的硬件回放。每个任务独立使用临时目录，四个任务并发，去掉 `--jobs 4` 可串行。

```sh
set -eu
build=target/p83build/one
work=$(mktemp -d)
python3 -m experiments.stage80direct.projects --compiler "$build/dist/kit/xdl" \
    --orc "$build/jit/release/xdl" --jobs 4 --out "$work/projects.json"
cmp "$work/projects.json" experiments/stage80direct/projects/results.json
python3 -m unittest discover -s experiments/stage80direct/projects -t .
```

[工程记录](results.json)的 `previous` 标识 [RC2 与包装版原记录](../../stage80second/results.json)，`library` 标识按[冻结实现](../__init__.py)生成的完整候选库文件清单。硬件复测每次仅复制实际绑定的 std.coding 及全部成员。`files` 标识它们和工程文件的相对路径到摘要的映射。`outputs` 和 `rc2_outputs` 分别为直接候选及回退后实际导出的四份文件摘要。`cost` 在两次硬件逐引脚核对通过后保留。最后一条命令离线复算来源和输入，并与[完整库根的带锁构建](locks/README.md)交叉核对双 RTL。锁迁移实跑另见该页。
