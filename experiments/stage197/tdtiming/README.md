# EG4S20NG88：先找回每一个受检端点

2027-01-02 UTC · 基线 `310d2fcd`。沿用[TD 默认种子 1](../../../docs/stage-197-td.md)、[分频灯实测](../tdcarry/joint.md)和[时序覆盖风险](../../../docs/studies/pir-regressions.md)。TD 的原 `final.rpt` 列 41 个最大值端点与 41 个最小值端点，正文各只展开十条，不能由第一条推断覆盖全部。原周期 41.666 ns，最差建立侧余量 36.136 ns，保持侧 0.468 ns。P34、P50 和 P23 分别为时钟、按键和灯；数据端无外部预算。

- 只在授权的离线 TD 对照中用原 RTL、ADC、SDC、同预设、同单线程和相同种子。布线、STA、bitgen 之后，导出普通用户 SDF 和可用的详细路径。核对正式报告的极值、所有有序接线、位置、设置与 1,259 帧完整负载。若条件不同，不能把时间贴到旧图上。
- 按实际弧和实际时钟沿检查上升及下降、最小及最大列、快慢角、时钟到达、建立保持和异步释放，明确共同路径修正与不确定度，按路径的起点、捕获端和类型分类。使用整数 ps 独立复算逐段到达、要求和最终余量，核对关键端和端点数量。不同端口不能由同一单元名称合并。SDF 若不能标明独立快慢角则只报告实际列，不自行命名。
- 对照 [OpenROAD #11751](https://github.com/The-OpenROAD-Project/OpenROAD/issues/11751) 与 [#11791](https://github.com/The-OpenROAD-Project/OpenROAD/pull/11791)，不能以其他沿或完整支路覆盖漏弧。故意删掉一条实际时钟或数据弧、交换沿或角、篡改延时、删端点、忽略共同路径修正，应分别检出。恢复再按原输入核对。明确没有预算、无延迟、缺模型及路径偏差，不填零或用被验收的厂家路径反推模型。只公开新写的程序、聚合数字与首差，保留原件于本机私有目录。

## 隔离采集

需要 Bash、CPU 3、bubblewrap、GNU time、timeout、Python 3.11 以上和维护者授权的 TD 2026.2_SP1 断网环境。沿用[原 36 份归档](../../../docs/stage-197-td.md#怎样读原件)的目录结构，ARCHIVE 指向原 `20270101-066b90fb`，包含 `yadan_blink/default-1/inputs`。TD_LOCK 为本机所有 TD 调用共用的锁文件，TD_ROOT 与 TD_LICENSE_DIR 为已配置的安装及许可目录。WORK 为新的私有目录，所有路径均使用绝对路径。

```bash
td=(flock -x "$TD_LOCK" taskset -c 3 python3 -B -m experiments.stage197.tdtiming.collect
    --archive "$ARCHIVE" --td-root "$TD_ROOT" --license-dir "$TD_LICENSE_DIR")
"${td[@]}" --step inventory --out "$WORK/inventory"
```

在 `XUMI_COMMAND` 后检查当前可用的命令，再读 `help` 返回的参数表。查询后只从成功产生的报告提取聚合指标，原始帮助、时序与位流均留在本机。采集时间不用于性能比较。

原报告与本次采集的内容对照在另一进程中完成。PILOT 是原 `pilot-eede0e55`。先核对两个对照的物理指标和全部主帧，再检查 PNL 的所有位置和连线。

```bash
verify=(taskset -c 3 python3 -B -m experiments.stage197.tdtiming.verify
    --archive "$ARCHIVE" --pilot "$PILOT")
"${verify[@]}" --sample "$WORK/inventory" --out "$WORK/identity"
```

## 两角与同一路径的修正开关

首次扩展 `report_timing_path` 没有指定对象，TD 虽返回零却报 `TMR-6527`，没有产生该文件。`report_timing_summary -ep_num 128 -path_num 1` 列出的端点是 27 组建立保持和 14 组恢复移除。后续在同一进程的 bitgen 和 SDF 导出之后增加每端最多 128 条路径的汇总，再分别要求 SLOW、FAST、SLOW_FAST 和关开公共路径悲观修正。在能获得对应文件时，要求核对每角是否真的仅筛选了所需角；仅切换修正开关时，路径相同的项应按带符号的实际修正量改变余量，恢复后原表逐端点一致。不同路径或角切换另列。若工具不接受设置或不生效则保留失败，不以空白列表示修正为零。

```bash
"${td[@]}" --step detailed --out "$WORK/detailed"
```

`3a10a580` 的 `-ep_num 128 -path_num 128` 恰给出 128 条最大和 128 条最小路径。最大路径只有 setup、无 recovery，已知缺项。追加将两个上限都扩大至 1,024 和 2,048，核对路径多重集及最差端点，不以受检行数相等推断路径对应。单角也检查同一上限的目录。保留原来每端 1 条的端点报告。若扩大后仍达到上限，只报实际取得的路径，不声明穷尽。

```bash
"${verify[@]}" --sample "$WORK/detailed" --out "$WORK/check"
```

[逐路径读取器](paths.py)从两个单角的 SDF 枚举实际寄存器发射到检查脚的有序路径，再用 `SLOW-2048.rpt` 和 `FAST-2048.rpt` 核实真实路径的每一级时延、末段与有符号要求的组合、发射和捕获插入差、不确定度和修正项。程序同时检查 SDF 与 PNL 每个动态端口的归属。独立角的晚到界与 STA 所列时钟延迟不一致，原始差值保留在 `clock_segments_minus_sta_ps`，依次是发射垫、发射网、捕获垫、捕获网。SDF 不读取厂商余量，也不通过屏蔽某个角消除差异。

原生程序单独参见[两级启动与完整分频灯](native/README.md)。没有额外的 TD 采集依赖，只消费同次布线的用户 SDF 和实际接线。

## 本轮采集与结果

采集入口 `f7723013`，检查入口 `f7074f63`。[聚合记录](evidence/f7074f63/report.json)分列原始 STA、SDF 保守边界、时钟分段偏差、修正开关及八个故障。参见[实际数值和原生余量的区别](../../../docs/stage-194-eg4-timing.md)。每角 1,160 条路径在 1,024 和 2,048 限制下完全相同；与 SDF 的独立枚举也一致。原摘要的最小侧 0.468 ns 是异步移除，不是数据保持。

同一份详细采集可用于三种原生观察对照。复跑上面的 detailed 采集和独立检查后，设 `SAMPLE="$WORK/detailed"`，按[原生入口](native/README.md#同机复跑)执行。正式采集不依赖 inventory 先成功；主机已确认命令可用时无需重复帮助查询。留存记录不含厂家原报告、原模型、私有表或位流。
