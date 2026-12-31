# 同一进程中改一项再撤回

## 预登记

第 143 阶段的 V1 从成功的 A 改到成功的 B，再回到 A，要重新编译 A 的执行计划。仅重放同一份输入不能回答这个问题。在同一个 `xumi --session-v1` 上使用可选的 `"edit_history":true`，要求能解释重建并保留一个成功的撤回点。

- [采样器](sample.xum)用[寄存槽](register.xum)保留一份具名样本。独立按整数字段组装输出，分别改变宽度、同宽字段顺序、子模块选择逻辑和 ROM 的内容。先全量生成，再撤回其中一项。每步重新输入复位，逐拍检查沿前和沿后；不同硬件不能把旧结果当作新结果，撤回时不能恢复先前的寄存器。
- 区分改变的源路径、实际参数、布局、镜像和重绑时序。未改动的兄弟定义应复用。激励和预期必须重新读取，错值的首拍、故障前缀和修复结果与干净进程一致。上一份编译或行为失败不得挤掉最近的成功撤回点。
- 对照原生解释器与 ORC，分别读取实际引擎、模式、计划命中和已核对样本数。显式事件独立建计划。不带新字段的请求按旧 V1 协议工作。

## 直接看镜像切换

下列命令在仓库根执行，只需当前的 `xumi` 和本目录的源码、镜像和向量。三个请求都从复位开始，标签由 9 换成 12 再换回 9；第二拍的输出是 2321、3089、2321。最后一条 `edit.plan` 应为 `undo`。编译器重建 `lookup` 与 `sample` 是正常现象，复用的是仿真计划。

```sh
x=$PWD/target/release/xumi
(
cd experiments/stage147edit
"$x" --session-v1 <<'JSON'
{"version":1,"top":"sample.xum","libs":["lookup.xum","register.xum"],"images":{"CODE":"code.hex"},"sim":"rows.jsonl","edit_history":true}
{"version":1,"top":"sample.xum","libs":["lookup.xum","register.xum"],"images":{"CODE":"alternate.hex"},"sim":"alternate.jsonl","edit_history":true}
{"version":1,"top":"sample.xum","libs":["lookup.xum","register.xum"],"images":{"CODE":"code.hex"},"sim":"rows.jsonl","edit_history":true}
JSON
)
```

## 隔离复测

宿主需要 Python 3.10+、Linux、bubblewrap、ldd 和 readelf。使用两套明确指定的可信程序。运行器只将测试所需文件、程序以及动态构建的相关共享库挂入临时工程，不挂 Python 和仓库。

```sh
python3 -m experiments.stage147edit "$old" --orc --baseline
python3 -m experiments.stage147edit "$jit" --orc
python3 -m experiments.stage147edit target/release/xumi
```

`old` 为第 143 阶段启用 ORC 的程序，`jit` 为改动后启用 ORC 的程序。无 `--orc` 只试解释器。[参考模型](__main__.py)对每组 73 拍分别按字段顺序算出期望，显式时钟把每拍展开为低电平、高电平两个事件。逐项核对工程产物、沿前后读数、首错前缀和故障包重放；包括撤回后复用、第三份新图挤掉最早一份计划和只改时序约束。

## 交错计时

仍用相同的 `sample`，参数 W 从 8 换到 129，实际寄存宽度为 12 和 133 位。每个参数都有 73 拍独立输入，首拍同步复位。使用 Linux、Python 3.10+、/proc 和 taskset；按当前机器选择两个不同物理核。对照同一份带 ORC 的 release 程序，A、R 使用普通 V1，B 只多一项 `edit_history:true`。三臂使用独立可执行文件副本，轮换六种顺序。

```sh
cargo build --locked --release --features llvm-orc --bin xumi
taskset -c 1,13 python3 -m experiments.stage147edit.measure target/undo.csv --run target/release/xumi
python3 -m experiments.stage147edit.measure experiments/stage147edit/undo.csv
```

每窗各 12 次新进程（单条 V1 至退出）、常驻首次、同参数重复请求及第一次换参。另开三个常驻进程分别预热两个配置，再轮换 101 对撤回、重做。每次收齐回复后核对所有读数、引擎和命中，不缓存输出。CSV 的 `wall` 是发出请求至收到完整一行的 ns，`cold` 是新进程含退出在内的 ns，`peak_kib` 为常驻进程已达到的峰值 KiB。汇总按 A、B、R 分列中位数 / P95（ms），再列逐轮 B 对 A、R 几何均值和 R 对 A 的变化率中位数，最后列各臂峰值中位数。

[开销和选择建议](../../docs/stage-147-edit.md)对应 `7f6f4300`。重放 `initial.csv` 时按 `2bb85193` 构建程序，保留当前版本的测量脚本。
