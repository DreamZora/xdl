# EG4S20NG88：布线资源报告能复原哪些连接？

2027-01-01，起点 `f585b5c5`。[TD 读取范围](../tddata/README.md) · [原逻辑与封装条件](../../../docs/stage-197-truth.md) · [第 194 阶段边界](../../../docs/roadmap.md#从算法改进到厂家对照)

## 预登记：接线不等于配置位

只使用 TD 2026.2_SP1 批处理入口、自有 `truth_probe` 电路和文档列出的具名资源查询。对照早先独立采集的原稿 PNL 与 2×2 窗。正常输出和用来检查它的路由资源表必须分开；不用专有接口或受保护库，不在公开环境传送芯片表、样本或许可。

1. 选择 EG4S20NG88、NA、种子 1、单线程，固定 P2…P5 到 P10，低四输入表 `0962`。逐项核对物理身份、新旧 PNL 的 6 个网和 45 项有序源宿对。报告 32 个 PIP 不意味着另 13 项就是固定边。只在当前设计完成布线后用 `routing_resource_check -dump_dr_graph` 查询。无设计的 `report_routing_resource` 首轮异常已在 [TD 入口](../tddata/README.md)单列。
2. 区分头部器件总数和有界图实收行数。先取 x0y41 至 x2y59，再用[公开位置图](../../../docs/stage-194-eg4-public.md)的 41×72 范围 x0y0 至 x40y71 复核。早先 x1y56 至 x2y57 有 876 条源记录、12,704 项后继，重复的同源同宿项有 256 个。三份报告的重叠区域要求**逐源逐宿含重复次数**相同。时钟、非时钟须能对账；若未逐对象标明类别，只接受总数而不借名字分类。单列边界外、图内无源行和重复名称，不按端点消重后声称恢复了全部开关。
3. [VPR 的开关身份规则](https://docs.verilogtorouting.org/en/latest/vpr/command_line_usage/)与[上游反例](../../../docs/studies/pir-regressions.md)提示同端点不能自动作为同一开关。此处按报告中的有向邻接追到 PNL 中下一条实际使用的导线，不把图外的同名后缀、跨区长线的名字、窗口边外导线推成连接证据。尤其 b、c 输入在边缘出现方向词变化；按两端的实际邻接逐跳验到各自的目的，不用坐标运算补边。输入 a…d、输出、常零分支分别列出已核对的相邻、端口边界及尚待确认的连接，不把 PNL 的 45 项作为图应有的 45 条直接边。
4. 独立故障应拒绝：重复源行或漏行、漏掉一份重复后继、把一个可达方向反过来、将 b 与 c 的一处去向互换或错连，只有头部总数而无连接的文件。每种都用原图重查恢复。未报告的站点内连线、物理时序、选择位与默认状态都不能以成功退出替代。本试验不生成位流、器件包或上板结果。

## 复核两个独立来源

[本轮结果与缺项](../../../docs/stage-194-eg4-graph.md)只适用于这组六网。复测需要已获许可的 TD 2026.2_SP1、Linux 上可用的非特权 `bwrap`、GNU time，以及两个早先独立取得的文件。只在获准本机使用。将 `TD_ROOT`、`TD_LICENSE_DIR` 指向安装根和授权目录，`PRIVATE` 指向私有归档下的新目录；`PRIOR`、`REFERENCE` 指向下面两个文件。不得把原件、TD 日志或安装材料交给公开 CI。

- `PRIOR`：[tddata](../tddata/) 用 `--flow routes` 得到的 `first/td/design.pnl`。
- `REFERENCE`：[tddata](../tddata/) 用 `--flow window` 得到的 `first/td/x1y56_x2y57_dr_object.dmp`。

```sh
set -eu
umask 077
mkdir "$PRIVATE"
python3 -B -m experiments.stage197.tdgraph \
  --td-root "$TD_ROOT" --license-dir "$TD_LICENSE_DIR" --out "$PRIVATE/capture"
python3 -B -m experiments.stage197.tdgraph.readback \
  --sample "$PRIVATE/capture" --prior "$PRIOR" --reference "$REFERENCE" \
  --out "$PRIVATE/check"
```

采集和核对分别运行在断网、无硬件的命名空间。第二个命令只挂所需报告、核对代码和运行环境，不挂 TD 或授权。返回零后看 `check/report.json` 中的 `device`、`window`、`reference`、`routes`、`rejected` 和 `restored`。若失败，只在隔离环境读 `check/diagnostics.log`，保留原目录，在新路径重查。
