# 原生综合消融：只统计需要数量的模式

2027-01-01 · [阶段合同](../../../docs/roadmap.md#从算法改进到厂家对照) · [综合与映射判据](../../../docs/studies/fabric-speed.md#综合与映射先保留字级结构再限制候选割)

## 实现前登记

基线 `31af85238c404752ef1979519627983dbfc50c1defd3220eeaf7ace658a27ff7` 的 `synth::alternatives` 每次给全片每个站点做一次哈希表计数。两份原包仅 LUT 与寄存模式就有 15,360 和 40,960 项。schema 1 的 LUT 和独立寄存器并不在综合时扣减数量；其中一项是否存在，只需在活电路使用它时找到第一个。既不能根据未使用的能力拒绝电路，也不能把已用掉的最后一份乘法器当作原来没有这个模式。schema 2 的多方案数量仍须完整计算。

- **基线和消融**：同一提交、同一工具链、两份独立 release 构建，只将模式统计恢复为基线方法得到 A/R；候选 B 不移动工作到器件加载器或布线器。保留同型电路遇到不同器件时各自的设计检查与原始错误优先级。不得改变开关、站点、布线尝试或后续检查。
- **反例**：把电路实际需要的 LUT 放在一个长站点序列的末项，删去必须报错，恢复后同一真值；不使用 LUT 的直通不能被拒。若同时缺输入与输出，首差仍由原电路单元顺序确定。两个不同的活无符号全积遇到 0、1、2 份精确几何匹配时应分别用 0、1、2 个硬乘法器；相近几何不能补足。既有 [RAM 回归](../../../tests/fabric_synth.rs)核对同时提供两种模式时的优先级、反沿写及互斥读写，连同 [schema 2 多银行](../../../tests/fabric_storage.rs) 和[异构逻辑](../../../tests/fabric_heterogeneous.rs)一并复验。
- **上游风险**：[Yosys #6151 及修复、FineMap 计时更正](../../../docs/studies/pir-regressions.md#从上游问题到-xumi-判据)分别对应遗漏原约束和基线编译参数不一致。此处不使用上游综合或其测量值，不改算术裁切、状态语义或映射选择；只改模式查询方法。错误、缺样、时钟义务减少、镜像或布局字节不一致均不允许判胜。

## 两族配对筛查

沿用 [186 的原始输入](../../stage186/benchmark/cases.py)、[192 的放置负载](../placement/README.md#真实器件的配对筛查)和 [186 配对判据](../../../docs/stage-186-bench.md)。iCE40 HX8K-CT256 使用 TraceTop 配置 split，门槛为两个独立八位寄存通道、16 个 DFF、52 个 LUT 和 1,043 个回放采样点。GateMate CCGM1A1-FBGA324 使用 masked_bank，门槛为 1 块 2048×10 RAM、11 个 DFF、26 个 LUT 和 4,125 个采样点，另核写入与实际落地。

每族同机两窗，各固定一核、每窗九轮。种子 1、7、41 每窗各三轮，A/R/B 的程序和探针各用独立副本，位置逐轮轮换。每次先在不挂载源码树、Python 或 EDA 的环境中交付，再用单独的 release 探针从同一次输入和器件读取原始硬件图，计时 `synth::synthesize` 返回映射单元所需的时间。核对每次生成的电路与 CLI 的 `circuit.json` 逐字节相同，网表、布局、镜像、实际资源和时序另按同种子跨版本核对，再从三个不同种子的镜像分别独立解码。每组进程限时 240 s；任一失败记录首差并停止，失败与超时不能剔除。

主项是同一已验器件与展开图上的完整技术映射，含模式查询、逻辑降级、RAM 选择、实际引脚和活电路生成。另列首次调用、前端展开、完整交付墙钟及其 CPU 和峰值，不能把小段速度作为整程提速。按种子和窗口配对统计：两窗中位节省均大于 5% 及同版噪声，95% 节省区间下界为正、P95 不升且无新增失败才认可改善。整程墙钟或峰值两窗均上升超过 5% 及同版噪声须调查。常驻编辑、时序签核、上板和厂家比较不在本轮筛查范围。

## 在 Actions 复跑

在持有完整历史的 Ubuntu Actions 运行器，用 [186 同版设备](../../../.github/targets/README.md#下载和复核原生数据)和 `native` 独立解码依赖，另装 GNU `time`。由宿主固定该次的 Rust 工具链、显式的 `FAMILY` 和 `DATA_ROOT`，根目录执行：

```sh
cargo test --locked --test fabric_synth_modes --test fabric_synth --test fabric_storage --test fabric_heterogeneous
bash experiments/stage192/synthesis/build.sh "$RUNNER_TEMP/pir192-synth"
python3 -B -m experiments.stage192.synthesis --build "$RUNNER_TEMP/pir192-synth" \
    --family "$FAMILY" --data-root "$DATA_ROOT" --out "$RUNNER_TEMP/evidence/synthesis"
```

[构建脚本](build.sh)在新目录中只对 `src/fabric/synth.rs` 反向应用集成分支的 `1858f8fb..aab00112` 两个改动。其余模块均来自当前提交。不能用历史整文件覆盖其他改动；补丁不匹配就失败。两组生产程序均不开启探针。[分段探针](probe.rs)在另一沙箱读原始输入和本次设备；另给它本次 CLI 电路用于计时后核对。

- 每次探针独立加载并校验设备、展开工程。主项 `synthesis_ns` 是在同一进程对这份固定输入进行 31 次完整重映射的中位数，不含序列化和字节比对；不复用映射结果。首个映射 `first_ns` 单列，`calls_ns` 保留全部 32 次。每个外层样本独立，31 次不能算作 31 对。每次映射都对账 CLI 字节。
- [计时与回读入口](__main__.py)把程序身份、构建、工作负载和环境写到 `environment.json`，54 组原值按执行顺序保存在 `rows.jsonl`。`frontend_ns` 只包含内存源码的展开与检查；`load_ns` 是原始设备读取与核验。`wall_ns`、`cpu_ns`、`peak_kib` 对应隔离的完整交付程序；不包括探针与独立解码。每个种子保存第一份交付，其余 17 份逐字节对照。
- `replay.json` 记录三个种子各自的独立镜像回放、实际硬件和时序复算。`summary.json` 的 `synthesis_improved` 只判技术映射，`investigate` 标出整程与峰值的双窗退化。判据沿用[成对统计](../../stage186/benchmark/summary.py)。
