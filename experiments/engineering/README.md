# 大型工程的表达成本与可执行验收

基线 `90e451d3`。每项对照普通写法和实际候选，分别记录实现、真实调用、首个错误、硬件代价、修复和可重跑入口。预登记以下独立场景；详细刺激和答案由未参与设计的会话隔离准备，冻结候选修订后才交给使用方。

| 阶段 | 保留任务及独立判据摘要 |
| --- | --- |
| 113 | 多站读数发布。按实例、状态和沿前后输出核算插拍与局部改接，排除改名、路径和注释噪声 |
| 114 | 多层货位读出。按坐标及每字位序独立核对负值、越界与布局交换 |
| 115 | 分拨记录和事件码共用停顿槽。按实际接受顺序核对身份、状态隔离与变更恢复 |
| 116 | 双向测量接口转接。比较每脚方向与实际交付；加错线、漏线、重驱动负例 |
| 117 | 配对取样后多端独立确认，按编号查反压、取消、漏发及重复 |
| 118 | 多笔预约和归还。按编号计数与排序，核对隐藏故障首差、内部状态与未触发覆盖 |
| 119 | 共享标定表的并行读取。对照独立数组，核对保持、同址和复位 |
| 120 | 已有模块的延时门控。独立模型和外部工具分别核对参数、引脚及延时 |
| 121 | 多规格裁切与尾块分配，按整数关系验证选项、更换参数、非法边界 |
| 122 | 状态扫描与分区告警。按逐位独立参考验证边界及同宽异义输入 |
| 123 | 多端口仪表的寄存器访问。按一次实际事务核对软硬件、取消及只读约束 |
| 124 | 改动中间叶后跟踪错误实例、重新诊断、撤销恢复与增量影响范围 |

新语义和拟正式收录组件须先过最小正反例、两个独立需求、保留迁移和配对修改。各臂使用同一默认模型设置、相同公开任务、给定文档与工具、15 分钟和最多两次公开反馈修订。新会话隔离作答，交错安排。保留首次结果、修复次数、误改、耗时、上下文范围及隐藏验收；无法观察的模型修订和 token 不估算。旧工程只作回归。工具和试用项分别标清实际验证范围，不从一次修改推断生产率。

## 合并复验

从仓库根构建。编译器修订 `70eb797f`、正式标准库 `856a0728`、联合采样例 `2ba5fa9f`。静态构建依赖见 [LLVM 21](../../docs/stage-7d3.md#静态单文件构建)，硬件回放用 Yosys 0.52、Icarus 12.0 和 vvp；隔离依赖见[单程序验收](../iteration/README.md#静态-orc-单文件验收)。

```sh
set -eu
cargo build --release --locked --bin xumi
LLVM_CONFIG=llvm-config-21 RUSTFLAGS="-C target-feature=+crt-static" \
  CARGO_PROFILE_RELEASE_STRIP=symbols cargo build --locked --release \
  --features llvm-orc --bin xumi --target x86_64-unknown-linux-gnu \
  --target-dir target/static-orc
xumi=target/release/xumi
jit=target/static-orc/x86_64-unknown-linux-gnu/release/xumi
out=$(mktemp -d)
python3 -m experiments.engineering.sampling "$xumi" "$jit" >"$out/sampling.json"
cmp experiments/engineering/sampling.json "$out/sampling.json"
python3 -m xumi_tools catalog check --std --compiler "$xumi"
python3 -m experiments.iteration.standalone "$xumi" >"$out/standalone.json"
cmp experiments/iteration/standalone.json "$out/standalone.json"
python3 -m experiments.iteration.standalone "$jit" --static-orc
```

[读数工程](../../examples/sampling/README.md)每档 257 拍，按接收和交付分别核对，比较的两个工程只替换叶实现。解释器与静态 ORC 都对照独立逐拍输入。3 档 × 2 版 × 4 种输出 × 综合前后共 48 次硬件回放。面积和深度由同一版 Yosys 对 SV 单独综合，见[原始记录](sampling.json)。编译器的结构级数不能替代这张表，更不能替代具体器件时序。

- **Rust。** 默认 `cargo test --locked --all-targets` 594 项通过；加 `--features llvm-orc` 616 项通过，重复项不相加。默认版另按[专项命令](../iteration/README.md#第-112-阶段的原始结果)通过 11 项。关闭默认特性核对库及差异、语法、展开、列表与库导入共 102 项。`cargo fmt --check` 和 `cargo clippy --locked --all-targets -- -D warnings` 通过。
- **前端。** 在合并版重放 [113](../../docs/stage-113.md#复测)、[114](../stage114/README.md)、[115](../stage115/README.md)、[116](../stage116/README.md)、[121](../stage121/README.md) 的公开及保留工程。旧版对照用 `90e451d3`。数组的二态与带未知位轨迹、载荷、成组接口、常量表和结构对照均与冻结记录吻合。另验数组作为泛型载荷时拒绝在被调用方读取坐标，撤销后恢复。
- **正式组件。** [流式](../stage117/README.md)的十档、派发和故障结果与试用根只差导入键。普通拼帧、成组派发和成组拼帧三个报告未变。多读[器件映射与位流](../../docs/stage-119.md#正式根合并复验)及[统计、编码、幅度](../../docs/stage-122.md#合并后的正式库复测)用正式根复跑。七个隔离调用工程用到了全部 22 个组件；两份带 RAM 的工程明确拒绝 ORC，其余五份共 37 拍另用 ORC 验证。
- **可选工具。** 用合并程序复验[属性和内部观测](../../docs/stage-118.md)、[外部 IP](../../docs/stage-120.md)、[配置生成](../../docs/stage-123.md)和[编辑器未保存修改](../../docs/stage-124.md)。外部 RTL 由独立工具执行；内部探针读的是经核对输出的外部仿真值。
- **兼容性。** [四语言六题](../stage94/README.md#复测完整矩阵)各 4,462 步与 11 项故障首差一致，`changed reports: []`。24 次阵列封装超限仍只算保护。另见[三类整机的同一程序复测](../../docs/stage-112-systems.md#第-124-阶段合并复验)，复位和时钟同时阻塞赋值的竞争反例单列。
