# 第 144～156 阶段的独立验收

基线 `1930cb20`，旧程序 `3f2e46a8`。按[路线图](../../docs/roadmap.md#第-144-至-156-阶段)区分公开回归、冻结后才打开的保留工程和独立修改。以下仅列要求；判据作者先封存独立模型与故障，不向实现者开放详细输入。独立修改从相同公开起点分组、交替派发，新会话同模型默认配置，15 分钟、首稿后至多两次公开修正。保留首差、误改、退出与超时；隐藏验收不作修正提示。无真人评审，不推断人类效率。

| 能力 | 独立任务与判据 |
| --- | --- |
| 144 并行构造 | 多通道检票牌：不同坐标独立保留、交换和覆盖，非二次幂与同宽别名。用独立逐项状态判读，不可把 F74 计入保留题 |
| 145 泛型 | 两类带符号和无符号的计量变换，同一规则随类型与宽度变化；逐项查符号、进位、非唯一绑定和错误修复 |
| 146 测试台 | 随输出返回应答的变延迟设备，乱序、取消与无触发，独立预期验证故障缩减后仍为同一首错 |
| 148 流与队列 | 多源突发装箱与退回凭证；按项与标签记账，覆盖非整组尾项、全满反压、乱序响应、重启及公平。每个候选单独检查实际调用 |
| 156 联合修改 | 跨文件更换共享传输格式及选择性插拍；只给局部依赖和公开判据，另查未涉及分支、过期快照、同型错接和超预算。对照常规修改与辅助修改的首稿、修复和完整回归 |

## 用两套解包程序复测

在仓库根按[普通和静态构建](../../docs/stage-7d3.md#静态单文件构建)及[验收包步骤](../stage136delivery/README.md)准备 `out`。宿主为 Linux x86-64，需要 Python 3.11+、bubblewrap、Git、本仓库 `legacy_v1.0.1` 标签、jq、Yosys（含 ABC）、Icarus 和 vvp。隔离环境只接收试验明确传入的程序、运行库和工程输入。每组使用新目录，日志按工作负载分别保存，遇到失败即停止该组。

```sh
for group in language simulation library storage system delivery; do
    sh experiments/through156/recheck.sh "$out/default/kit" "$out/orc/kit" "$out/$group" "$group" || break
done
```

- `language`：同一掩码更新的两种源码、窗口与记录器、泛型计量和独立修改，含四输出回放。
- `simulation`：原生反馈测试台、首错缩减、计划撤回、分片复用、宽值与未知位。
- `library`：用解包标准库复查七项新组件，包含独立合帧、短尾与信用回收。只重放仿真的子项带 `--simulation-only`，其余硬件判据见各组原始报告。
- `storage`：存储筛选与锁、流适配与容量、有限日历及跨阶段反例。
- `system`：协议监测与回放、控制、阵列和变长流三类配置的硬件验证。
- `delivery`：接口协商与迁移、故障回退、草稿和未覆盖接线，另验普通构建的命令入口。

`physical` 独立运行。先审阅[硬宏选择](../stage149/macro/README.md)和[目标包](../stage154/README.md)实际执行的任务。按[器件说明](../stage154/README.md)配置 `pnr`、`XUMI_ICE_ROOT`、IceStorm 工具和模型，按[时序复测](../stage154/sta/README.md)配置 OpenSTA、`XUMI_LIBERTY`。该组运行受信任任务，核对硬块映射、位流、组合多钟设计、银行和三工艺角时序。

```sh
sh experiments/through156/recheck.sh "$out/default/kit" "$out/orc/kit" "$out/physical" physical "$pnr"
```

## 合并后计时

`old` 与 `new` 分别指向 `3f2e46a8` 和 `4a0af7b5` 的静态构建目录，各含 `xumi` 和同修订的 `examples/engine_reuse`。沿用[交错协议](../stage147compile/README.md)，两个不同核心各一窗，勿并发其他计时。第一行重新测量；只复核[本次样本](replay.csv)用第二行。

```sh
taskset -c 18,20 python3 -m experiments.stage147compile target/combined.csv --builds "$old" "$new"
python3 -m experiments.stage147compile experiments/through156/replay.csv
```
