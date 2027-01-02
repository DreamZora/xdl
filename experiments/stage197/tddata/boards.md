# 未参与校准的 YADAN 物理工程

2027-01-02 UTC，程序起点 `61bb7861`，沿用[跨位置外推](sites.md)修订 `284f3d3e`。这次不放单表。独立核对[历史工程](../../../docs/stage-197-td.md) `066b90fb` 的 TD 文件。只读取私有目录 `20270101-066b90fb`，不覆盖原样本。用相同 TD 版本、输入、策略、种子与单线程重新生成，在 bitgen **之后**追加一次 `write_pnl`。保留原导入、同步链、门级及布局资源、时钟、引脚及诊断判据。新进程和历史文件分别通过全部传输校验，再比较主帧；若有不同按首次帧差另列，不能拿本次布局解释过去的输出。

- 输入：默认策略下的手写和 Xumi 导出的分频灯、Xumi 导出的串口监视器，种子 1、7、41；另对 Xumi 导出的串口用 area、runtime、timing 的种子 1，共 12 项。先检查默认组种子 1 的两个导出题，查明报告中的字段拼写，不用该组重新标定器件表。输入 RTL 与引脚、时序约束来自各自的冻结原件。
- 只接受同一 EG4S20NG88/NA 对照。对照[上游易错处](../../../docs/studies/pir-regressions.md)，由 PNL 原样取得所有 M 实例、实际站点、模式和 `INIT_LUT0` 声明，逐一按 16 个行号从**原历史位流**读回。不得挑选有非零内容或某一种用途的表。无声明时单列，不能补猜为零。按设计和模式列完整/缺项/失败计数；若寄存、进位或分布式存储的实际写入与显式属性不同，列具体首差，不能用输出反推声明。L 或另一张表分列，未测不计。
- 错一位逻辑、错误站点、旧中线规则、漏掉一张表、重复占位及恢复都要检查。旧中线规则仅在实际位置能够区分时计入。原始镜像、布线、网表和逐位数据只留授权本机；报告不声称能独立解码整片布线、生成完整镜像或证明芯片行为。

### 先确认字段和判据

`eede0e55` 的两个初查工程中，手写物理原语的 `INIT_LUT0` 在 TD 自动映射中写作 `LUT0=(…)`，有些实例只有 `MODE:RIPPLE` 和 `ALUTYPE`，或仅有寄存器配置。**在读取这些位置的历史负载前**冻结解析规则：直接常量只接受原宽度 16，布尔式中 A、B、C、D 分别是地址位 0～3；只接受括号、0/1、取反、与和或。以全部 16 行分别判定，拒绝其余语法和重复声明，不执行文本。只有 ALUTYPE、没有属性的寄存器及没有 LUT0 方程的实例均记为缺声明。未知坐标、错位置类型和漏实例不能归为缺声明。

[首次多实例结果](evidence/2042f510/report.json)：12 对主帧全等，224 个 M 实例中有明确 LUT0 方程的 179 个全部相符，其中 9 个结果为全零；25 个 RIPPLE 和 20 个未给出模式的实例没有该字段。旧中线规则在 30 张表上读错。漏实例、重复位置、改一行、错位置和非法布尔式均检出。这里未检查其余表。

## 同址可否同时解释多张表？

先登记扩展问题。上述 12 份 PNL 中另有 145 张 M.F1，223 个 L 实例中 71 个 RIPPLE 给出四份 INIT，120 个 LOGIC 给四份布尔式，15 个 LOGIC 只给两份，17 个没有该声明。预期总计 **1,118 张**，其中 284 张为显式进位常量、834 张为组合方程。缺声明的不补零。位置由原五处训练和 x1y56 的各功能独立标签确定；同片多表不能共用物理位址。对每个位置只用同一行列位移和该功能自己的行序，不允许用 YADAN 结果修补偏移。拒绝替换同址不同表、互换 F/G、少一行、错误进位初值。额外一张表有偏差即保留全部失败与模式，不能当成全通过。数据源仍是 `066b90fb` 的先前历史交付，不把同一批工程再计作盲测。

## 离线复核命令

依[原始正式复跑](../../../docs/stage-197-td.md)保留受测修订的输入，令 HISTORY 指向私有原件 `20270101-066b90fb`，其中应有三种设计的顶层和每份输入、报告与位流。不要用本轮工作树重新导出。ORIGINAL 指向[位置预测](sites.md#复跑)使用的 PRIVATE；FIELDS 为[十张额外表](../tdhalves/README.md)的 `prepared/fields.json`。新任务另设不存在的 RUN。

```bash
set -eu
umask 077
mkdir "$RUN"
for group in pilot others; do
    taskset -c 12 python3 -B -m experiments.stage197.tddata.boards --history "$HISTORY" \
        --td-root "$TD_ROOT" --license-dir "$TD_LICENSE_DIR" --group "$group" --out "$RUN/$group"
done
taskset -c 12 python3 -B -m experiments.stage197.tddata.workloads \
    --history "$HISTORY" --pilot "$RUN/pilot" --others "$RUN/others" \
    --planes "$ORIGINAL/planes" --package "$ORIGINAL/resources/inventory" \
    --training "$ORIGINAL/train" --fields "$FIELDS" --out "$RUN/results"
```

检查 [12 份实测](evidence/26ad7f2a/report.json)的 `controls[].all_tables`，分开核对可读回、无声明、与声明不同的数目。无声明属于未测。若缺原件，不要用新结果替代旧输入。

## 用通用裸镜像入口重查同一批文件

基线 `82d32371`，预期不使用 `workloads.py` 恢复的真值；由 PNL 未转换的声明重新计算。前一轮位置核对已使用过相同文件，不算新外推。训练输入是五对固定站点与十二张独立表的训练标签。按公开 35 × 70 的逻辑块位置和原行列位移，一份器件数据声明全部 2,450 块的 **29,400 张表、470,400 个互不重叠地址**。这只是表内容视图，没有真实开关和板级端口，不能用于生成芯片配置。坐标推测和实际核实必须分别计数。

只查原历史文件，不改文件、提取主帧或先转换镜像。TD 的二进制区除 C1 的用户码、各处校验及主帧负载外，其余命令字段在历史样本中固定。按[传输边界](../../../docs/stage-197-frames.md)仅从一份参考读取独立命令模板；每个文件的日期、设计名和用户码明确放入私有头部声明，用户码按 32 个二进制字符从高位到低位解读，另须对应 C1。两项校验须由整个实际文件覆盖。不给检查器任何 PNL 内容、布局、网表或预期值，只用实际 `--site` 选择项。不得向生产器提供此读取专用模板。

同一 Actions 程序每份必须从 1,280 个块还原所有被查询表。只上传按设计统计数字。缺命令、文件头错误、末帧错、料号错须报 `E_DEVICE_INSPECT` 且无部分结果；同一份镜像用合法但错误的行序时传输仍可通过，实际方程必须识别该错误。恢复后按**原始 1,118 张表**核实，保留无声明的 222 项；不能将该工具内的重编码当作独立回读的替代。

[原生验收汇总](evidence/e5bf1663/summary.json)。在前述复跑环境中，KIT 另用 [Actions 53226184791](https://github.com/DreamZora/xumi/actions/runs/53226184791) 的 `pir-linux-x86_64`，必须是 `82d32371`。

```bash
taskset -c 12 python3 -B -m experiments.stage197.tddata.native --kit "$KIT" \
    --history "$HISTORY" --pilot "$RUN/pilot" --others "$RUN/others" \
    --planes "$ORIGINAL/planes" --package "$ORIGINAL/resources/inventory" \
    --training "$ORIGINAL/train" --fields "$FIELDS" --out "$RUN/native"
```

`prepared/` 中的所有输入仅供本机读回，不能公开分发。每个文件只向 Xumi 挂载它自己的 `device.toml`、归档原图及程序运行库，按 PNL 中的显式角色拼成单次具名查询。结果以原声明计算，不从前一轮的解码值导入。
