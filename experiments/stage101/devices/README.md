# 第 101 阶段器件输出验收

以 `cedfa971` 的工程和当前交付程序为输入。沿用 [HX1K](../../verified_ram/README.md) 与 [HX8K](../../../docs/verified-system.md) 的独立向量、故障模型、器件引脚和原始模型。种子均为 41，使用 nextpnr 的 HX1K-TQ144 或 HX8K-CT256 数据库。未上板，不模拟亚稳态或延迟。

| 设计 | 参考和观察对象 | 拒绝条件 |
| --- | --- | --- |
| 512×16 独立读写口 | 按位更新软件数组，检查首个复位沿起的当前和延迟输出，含原始外部引脚 | 漏写、掩码或数据错接、INIT 改位、冷启动偏差 |
| 双域采集 | 分开记录接受、接收、物理写入和原始读口；从第一事件起按 Xumi 已知位核对 | 跨复位写丢失、重复写和额外接受；未初始化的 X 不能折算成零 |
| RV32I 启动 | 先核对固件机器字，再按两次启动的指令和总线预期检查发起、提交和 GPIO | 裸 RAM 初始值错误、悬空进位、复位后保留数据错误 |

四种输出均核对 Xumi 来源映射、通用综合和器件映射。逻辑量、触发器与实际硬块分列。对能装下的实现检查布局、布线、位流回读和重放；超容量以真实布图拒绝为据。保留原有故障注入和恢复。器件各自使用固定时钟目标，分别报告数字行为与同域建立估计。检查合并、复制与删除后的来源，不能从工具产生的名字推断唯一关系。

工具与路径设置见 [第 11 阶段](../../../docs/stage-11.md)。从仓库根使用 Python 3.11+；输出目录必须尚未存在。原始硬件文件与日志留在 `target/`，各项目实测摘要归档到 [devices](../../../docs/measurements/stage-101/devices/)。

```sh
source target/p38/env.sh
p=$(mktemp -d)
x=target/release/xumi
python3 -m experiments.stage101.devices.memory --compiler "$x" --work "$p/hx"
python3 -m experiments.stage101.devices.boot --compiler "$x" --work "$p/boot"
python3 -m experiments.stage101.devices.lineage --hx "$p/hx" --boot "$p/boot" >"$p/lineage.json"
python3 -m experiments.stage101.devices.origin --compiler "$x" --work "$p/origin"
```

在每个工作目录查看 `results.json`。双域采集、掩码存储的交付文件分别在 `hx/dual`、`hx/masked`。掩码存储的 SV 和双域采集的字级 RTLIL 由原验收入口重建，逐字节核对输入后复用相同的映射，布线结果分别位于 `hx/reference/masked`、`hx/reference/dual/seed41`。其余布线输出位于各设计下的格式目录。完整来源统计使用这次构建生成的同一组文件，需要保留工作目录。另见[物理实现、故障与边界](../../../docs/stage-101-devices.md)。

[候选复核](candidate.py)重建双域映射时使用当前显式包和新生成的锁。第 101 阶段的旧工作目录须保留当时的 [1.1.0 锁](ram-1.1.0.lock)，只用于核对历史来源。即使候选成功映射，也不能将新生成的锁补到旧工作目录。1.1.1 修复单模块时序输入后，仍须逐字节核对实际的双域 RTLIL、IR、来源表、综合前后网表；不能用更新锁文件代替硬件复核。
