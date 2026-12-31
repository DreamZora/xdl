# 87f　跨工程长会话的复用边界

## 启动前登记

本组核对功能和常驻内存。无插桩 RC2、86e 与后续 86f 分别在同一程序的全新进程和连续 V1 进程中重放。另在隔离源码中仅增加分支标记，逐请求复核实际路径。静态程序的观测用于判断行为和内存。探针不参与内存比较。本组不计时，不改编译器或默认值。

- [Bucket](Bucket.xum) 和 [Fold](Fold.xum) 定义按使能累加或累减的 8 位状态及组合预览。两工程使用同名顶层和叶模块，第三种组织方式通过显式导入换同名绑定。每轮改变输入、局部参数和库标识，重复 101 轮。每个操作在连续会话与无历史的独立进程均执行。独立 Python 逐沿预期包括复位优先、回绕、当前输入对沿前预览的影响、沿后全部输出。按完整回复字节检查定义顺序、计划命中、激励计数、引擎和所有诊断。先在无旧快照时失败，再成功构建。失败后区分发布前的源码错误和发布后的仿真错误。
- 探针单列无旧快照、普通未命中、旧快照不具备复用条件或当前带绑定、精确命中。区分未建立仿真计划的硬件命中与建立过计划的普通构建。部分参数覆盖后首次再提供全部同值参数仍走普通构建。任何错拍、错位、假命中、行为差异或无法恢复立即停止。
- 每次常驻回复后读取 Linux 进程私有页、PSS、RSS、VmHWM、文件描述符数量与进程身份。保留全部读数，按相同操作分别比较首轮、第 11 轮、末轮和后半段。每轮最后一个动作回到同一工程和同一类计划。末轮相对第 11 轮私有页增长超过 10%、相同位置文件描述符增加或进程更换须复核。另报第 51～101 轮的范围。分开看无插桩程序，不将峰值当成活对象大小，不从有限重复推断内存上界。

## 追加内存复核

首组 RC2 和 86f 的部分私有页读数低于 400 KiB，同次 RSS 仍超过 4,500 KiB。保留全部记录。对三份无插桩程序各另取一个临时文件副本，核对程序字节相同、设备与 inode 的组合不同，只运行同序常驻请求，不启动冷建进程，不计时。每次同时保存私有干净页和脏页，核对逐条结果。按首组的相同位置和增长线报告，不混合样本。此项只能说明独立程序文件下的观察情况。

## 从仓库根复测

离线核对以 Python 3.14 执行。紧凑 JSON 归档保留进程编号、启动时钟滴答、逐步内存、请求及文件集合与冷热回复的 SHA-256。分支探针另存每步的观测标记和完整回复摘要。复算重建独立预期，不需运行 XDL。

```sh
python3 -m experiments.stage87long
python3 -m unittest discover -s experiments/stage87long -t .
```

重新采集使用 Linux x86-64 的 procfs，需允许执行临时文件。先准备 [RC2 实包](../stage83build/README.md)、[86e](../stage86session/README.md) 和 [86f](../stage86first/build.py) 静态构建。Rust 1.99、Cargo 离线依赖和完整 Git 历史要求沿用 86e。以下示例保留原目录并使用空白目标路径。若复用已有构建，分别指定原工作目录和新探针目录。每个探针只在独立副本的 project.rs 插入分支记录，原件不变。

```sh
out="$PWD/target/new87long"
mkdir "$out"
rc=target/p83build/one/dist/kit/xdl
taskset -c 1-4 python3 -m experiments.stage86session.build "$out/e"
taskset -c 1-4 python3 -m experiments.stage86first.build "$out/f"
taskset -c 5 python3 -m experiments.stage87long.run rc2 "$rc" --out "$out/rc2.json.gz"
for v in e f
do
  taskset -c 1-4 python3 -m experiments.stage87long.probe "$out/$v" "$out/probe-$v"
  taskset -c 5 python3 -m experiments.stage87long.run "86$v" "$out/$v" \
    --probe "$out/probe-$v" --out "$out/86$v.json.gz"
done
exe=target/x86_64-unknown-linux-gnu/release/xdl
taskset -c 4 python3 -m experiments.stage87long.isolated \
  "$rc" "$out/e/$exe" "$out/f/$exe" "$out/isolated.json.gz"
python3 -m experiments.stage87long "$out"
```

采集时 V1 的每次回复先按原始字节核对再取摘要。每个冷建使用新进程和同一次写入的文件。连续会话中的仿真失败与建模前的编译错误都要求进程在关闭输入后以 1 退出，成功的单次进程以 0 退出。私有页取 smaps_rollup 的 Private_Clean 加 Private_Dirty，PSS 与 RSS 取同一文件，VmHWM 取 status。复测输出只判断自身的增长与错误，不要求内存读数逐字节相同。
