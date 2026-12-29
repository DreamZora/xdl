# 编译期计算用于原尺寸卷积与跨包改名

## 同一份输入为什么要用两种阵列

[第 102 阶段](stage-102-tensor.md)的两档小任务都有尾块。仅靠它们分不清“最后一块占余数行”和“余数为零时，最后一块占满所有行”。因此另用一份 N5 原始输入，按两种形状切分 84×1375×25 的矩阵。6×5 在两个方向上都整除，8×7 的两个方向都剩下 4 项。若把整除当成没有最后一块，前者的两条轴都错。

[原任务和跨包范围](../experiments/compile_time/domains/tile/README.md)分别登记于 `191fc132`、`38de8c37`。本组与[小任务、故障及常驻编辑](compile-time-integration.md)共用[迁移源码](../experiments/compile_time/integration/design.py) `c0a0b8d1`，不重新统计小任务的硬件回放。先用 `5b30046c` 开发版跑原工程，四档结果分别与[小任务](measurements/stage-102/tensor/small.json)和[N5](measurements/stage-102/tensor/n5.json)的历史归档逐项一致。输入和许可沿用[原始约定](../experiments/stage102/tensor/README.md)。

## 原式、派生量、局部函数分别算出的电路

验收时分别传入同一组矩阵和物理尺寸。原式额外接受两个分块数，派生版和局部函数版只接受前七个参数。独立判据按行、列坐标切片，查最后一个切片实有多少成员，再从实际 `engine.mesh` 的已绑定特化读出 HR、HC 进行对照。检查 `engine.store` 的 D 是否等于写入总数，另看 W、N 超出验证点的延迟组件是否仍正常工作。

预检工具最初直接读取 IR 顶层的 `constraints`，迁移版移除四条约束后该字段不再出现。改查公开签名 `signature.constraints` 后，原式有四项，两种迁移版均为空。没有跳过约束检查。见[修正](../experiments/compile_time/domains/tile/__main__.py) `e9cb4b39`。

[实测结果](../experiments/compile_time/domains/tile/results.json)用 `26f2e6d7` 的同一份 release 程序运行三版顶层。每版 171,342 拍，逐拍核对所有输出。每次提交最后一个地址前故意停顿七拍，再从各银行乱序读回全部字。独立参考逐项核对每组 2,100 个 INT32 和软件还原的 24,576 个字节，包括间隙。两个输入流水配置分别为 (W,N)=(90,2)、(122,4)，均收到 `N_UNVERIFIED_PARAMS` 后继续执行。

| 阵列 | 行块 × 列块 | 最后一块的有效行 × 列 | 部分和槽 | 实际写入 / 扫描 | 末次落地拍 / 总拍数 |
| --- | --- | --- | ---: | ---: | ---: |
| 6×5 | 14×5 | 6×5 | 2,887,500 | 350 / 350 | 104,683 / 105,033 |
| 8×7 | 11×4 | 4×4 | 3,388,000 | 275 / 275 | 66,034 / 66,309 |

各档在三版中都保留 8 个不同特化。6×5 有 71 个子实例、1,175 位寄存器和 67,200 位 RAM；8×7 有 130 个子实例、2,316 位寄存器和 70,400 位 RAM。三版的四路输出关闭来源注释后，按档、按格式逐字节相同。两份移植都没有增加硬件或时钟拍数。原尺寸未跑外部综合和器件布局。函数版在九份工程文件中共 203 行，比直接派生版多 5 行，适合两个轴须一起修改尾块规则的情形。

## 改名时先看调用点

在两档小任务的局部函数版中，只将结果库 `image.xdl` 的 `row_data` 改为 `stripe`，同一输入位宽仍使旧调用在 `engine.xdl:63:13` 报 `E_PORT`。诊断同时指出 `engine.store`、子模块的特化参数和声明位置。调用方也改名后，双 RTL 都接上了 `.stripe`，旧映射被 `E_STALE_MAP` 拒绝。按原样撤回两份源码，四路导出和 `netmap` 与编辑前逐字节一致。正确改名和撤回后各重放 265、531 拍，全部符合独立预期。

## 复测

使用 Linux x86-64、Python 3.10+ 及开发版 Rust 编译器。先按[原输入说明](../experiments/stage102/tensor/README.md#复测)准备 `target/n5` 对应的上游文件和 `trace/trace.bin`。从仓库根执行，临时工作区要能容纳完整 JSONL 轨迹。脚本通过三个显式库根直接调用给定程序，仿真只用解释器，标准输出为汇总 JSON。

```sh
cargo build --locked --release --bin xdl
python3 -m experiments.compile_time.domains.tile --compiler target/release/xdl > target/tile.json
diff -u experiments/compile_time/domains/tile/results.json target/tile.json
```
