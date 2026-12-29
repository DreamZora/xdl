# 第 100 阶段　编辑、仿真与交付的计时合同

比较 `728c782b` 与同一工具链构建的开发版。第一项调查是 V1 同时输出四种文本和来源映射的成本。第 94 阶段的 `mac1` 试运行中，常驻进程单独返回映射比返回四种文本等待更久。假设主要可消除成本是为每条门级连线构建通用 JSON 对象。先测量，不改默认生成内容。

| 用户操作 | 固定输入与判据 |
| --- | --- |
| 首次检查、首个仿真、错误、恢复、长回放 | [94 的独立整数模型](../stage94/spec.py) 产生 `mac1`，宽度 9，右移 4，两级停顿。沿前、沿后核对。长回放连续重复 16 轮，跨轮保留旧值，第一拍复位。反转第 1,025 项 `dout` 并追加坏 JSON，须先报该项，恢复后从初态开始 |
| 双钟显式事件 | 同一模型的 `cdc`，源和目的停钟、同时沿与取消。把高脉冲还原为高低两个事件，核对实际有效沿和保持。首错改第 1,025 个事件的 `ri` |
| 叶模块、签名编辑 | [Pair](../../examples/hierarchy/Pair.xdl) 的计数器步长 1 改 2，撤回。W 从 8 改 16，核对独立计数、两路状态、实际重建和复用。非法引用报错后恢复，检查坏输入未污染结果 |
| 四格式与映射 | MAC、双域事件桥和层次计数器的 Verilog、SystemVerilog、字级 RTLIL、门级 RTLIL，分开测四格式、映射、同时交付。逐字节对照完整 V1 回复，另与独立 CLI 输出及 `--verify-map` 联查，检查过期映射、混合仿真、关闭源码注释 |
| 负对照 | 沿用 [F62](../independent_replay/README.md) 三份独立可执行文件和[六种轮序](../stage74/__init__.py)。同程序 A/R 为基线，B 分别为同程序、单项修改和合并候选。每个组、每种负载分别开进程，不跨进程借用热状态 |

复核输入与预期后采集。正式窗口避开并发重建，每窗同一 CPU 依次测各角色 102 轮，分两个窗口。墙钟从发出完整修改请求到收到完整回包，校验不纳入计时。另记首字节、进程 CPU、调度等待和进程累计峰值。第一条请求含尚未结束的启动时间。以同窗两个基线 P95 的较大者为参照，超过 5% 单列，逐窗报告绝对等待、差值及是否重复。按相同名称区分 MAC、双域和层次工程。仅同类操作跨两窗一致且超过负对照波动才判稳定，不能从混跑、首字节或单次样本推断用户总等待变化。无稳定收益保留原路径。

纯内核分段用无插桩的 [profile_replay](../../examples/profile_replay.rs) 独立核对，不从 V1 总时长相减推断。可选 ORC 与普通解释器分别验收，未知位、多钟和过宽拒绝单列。缓存输入、镜像与约束变化复用现有回归。复测命令随实测记录给出。

## 从仓库根复跑

Linux 上需 Rust、Cargo 的锁定依赖、Python 3.11+、util-linux 的 taskset。基线与合并版取 `728c782b` 与 `01bb0902`。单项版从基线仅替换映射、V1 两个文件。先执行 `check` 两轮核对完整回复、CLI 1 行与 256 行批次、首错前缀和旧图拒绝。再在独占窗口中运行 `measure`。每组文件自动重建，不覆盖旧结果。ORC 的命令见[引擎实测](orc/README.md)。

```sh
d=target/measure100
bash experiments/stage100/build.sh "$d"
run() {
  python3 -m experiments.stage100 "$1" "$d/base/target/release/xdl" \
    "$d/solo/target/release/xdl" "$d/merged/target/release/xdl" "$d/$1"
}
run check
run measure
python3 -m experiments.stage100.report "$d/measure" > "$d/summary.csv"
taskset -c 10 "$d/phases/target/release/examples/stage100" > "$d/phases.csv"
taskset -c 10 "$d/merged/target/release/examples/measure_timing" > "$d/timing.csv"
```

`phases` 只在独立的计时副本中开放现有的内部展开函数。对乘加和移位队列分别测 101 次词法加语法、展开加语义检查，每次将完整硬件图与正常编译核对。`measure_timing` 对比五类约束或逻辑变化的 101 对冷热构建。两项都不修改待测程序。运行[合并应用](applications/README.md)对照版本时，两份程序必须读取同一份工程和源码库。
