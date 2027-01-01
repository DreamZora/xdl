# TD 的同一条线路，只改四输入表时会改多少位

2027-01-01 · 基线 `62baffee` · [同型号的传输格式](../../../docs/stage-197-frames.md) · [上游回归清单](../../../docs/studies/pir-regressions.md)

## 预登记

在 TD 2026.2_SP1 中手工例化一只 [UG301 v1.5 §20](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/技术文档/EG4/使用指南/8fh487dsjhwre78gion3q4/UG301_EAGLE%20Series%20FPGA%20Libraries%20Guide%20for%20HDL%20Designs.pdf) 支持的 `EG_PHY_MSLICE`，
以 LOGIC 模式用低半部的 `a[0]…d[0]` 和 `f[0]`。保持器件 EG4S20NG88、档位 NA、种子 1、单线程、
封装绑定（P2、P3、P4、P5 → P10，LVCMOS33）、设计名和其余参数不变。这是独立的封装输入，不接实板，不用于下载。UG301 表中将 16 位初值上限印为 `16'h1111`，
故高位为 1 的反相例另验 TD 是否实际接受和保留，不据该文字直接断言。

| 名称 | 掩码 | 相对第一份变化的行 | 若同址同线、每行存一次，主帧预期变化位数 |
| --- | --- | --- | ---: |
| first | 0962 | 无 | 0 |
| single | 0D62 | 10 | 1 |
| other | 0C2D | 0、1、2、3、6、8、10 | 7 |
| inverse | F69D | 0…15 | 16 |
| restore | 0962 | 无 | 0 |

按 [Yosys 的四输入表](https://github.com/YosysHQ/yosys/blob/890d930490ade901aa9cd5f9406ac8a476d7964f/techlibs/anlogic/cells_sim.v#L114-L128)
以 `a + 2b + 4c + 8d` 为逻辑行号。第一份为真行 1、5、6、8、11，另一份为 0、2、3、5、10、11。逐行检查四个输入各自影响输出、任一对调都能区分，
检查第二份不同函数和反相稿的差集。单行差必须同时在七行差内，七行差又应全部在反相差中。
这里仅比较用户初值对应的**差异数与集合关系**，不导出未授权的位址表，不凭黑盒推断真实 LUT 的硬件行为。

## 哪些情况下可以归因

- [Yosys 公开物理声明](https://github.com/YosysHQ/yosys/blob/890d930490ade901aa9cd5f9406ac8a476d7964f/techlibs/anlogic/eagle_bb.v#L793-L827)是黑盒，不能拿名字证明表输入顺序。沿用[双输出共享位与站内直通反例](../../../docs/studies/pir-regressions.md)的教训，必须检查另一半表、输出选择、物理引脚次序、所有驱动和负载；不同开关可有相同起终点。
- 先用 [SWUG105 TD2026.2](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/软件工具/SWUG/SWUG105_TangDynasty%20TCL%20Command%20User%20Guide_TD2026.2.pdf) 的 `write_verilog`、`report_cells -connection -pin_loc`、`report_nets -connection`、`report_property` 观察本题接线。核对门级、布线后与交付前实报对象；不可用相同种子和相同资源数代替同址同线。
- 若在已布线设计中目标参数为可写，优先按 §4.5.13 对**本题这一对象**使用 `set_property` 后分别导出修改结果，期间不运行布局、布线和重新优化；必须核对真实生效参数。不可写、工具拒绝或不生效就保留该结果，不触碰只读设置。另用各自原始 Verilog 全流程实现；如标准命令未给出逐段布线可比较依据，只报告同址、连接与观察到的差异，不声称物理路径完全相同或独占位义。
- 位数仅在每一份常规无压缩镜像的 1,259 × 488 字节主帧负载中计，不含块长、命令、校验、尾零和时间。按[原校验规则](../../../docs/stage-197-frames.md#哪些字节参加校验)核对所有主帧和两个文件校验。独立副本分别交换输入、改动位置、指定错误期望和破坏主帧，检查各自的首错；原件撤回后恢复。
- 运行只限获准的离线 TD 对照和自有输出核对，用原有 `bwrap` 路径隔离、只读挂载安装和授权目录、空 HOME、无网络与实物设备。限十余次普通 TD 进程。原件仅在受控私有目录，不向仓库提交。

## 校准后补充

首次 `34ec39f6` 单独检查原稿，TD 明确报告 `INIT_LUT0` 为只读，不执行 `set_property`，各稿独立全量实现。
物理 MSLICE 的另一半也计入用量，因此应核对 1 个主体、2 张物理表（第二张初值全零、输出悬空）、0 个寄存器，
不能据用量 2 认定出现了第二个逻辑输出。`HDL-5317` 报未连接的使能脚；后续将未用输入固定为 0。
`report_nets {*}` 实际未找到名字为星号的网，改传 `[get_nets *]` 并另按 SWUG105 §4.3.8 保留最终 SDF。
即使实测同址、相同连接和 SDF 中逐段端点延迟一致，不能据此推出开关序列相同。

## 在获准的 TD 对照机上复跑

按[离线环境要求](../../../docs/stage-197-td.md#一次只收一个样本)准备安装根 `td`、授权目录 `license_dir` 和可用逻辑核 `cpu`。
本组使用受信任 Linux x86-64、Python 3.14.4、TD 2026.2_SP1、bubblewrap、GNU time、timeout 和 taskset。
保持一次只运行一个样本；不在公开运行器运行，不公开原始日志、工程和位流。父目录须为私有、新建。

```sh
umask 077
mkdir -p .archives/through197/tdtruth
run=$(mktemp -d .archives/through197/tdtruth/tables.XXXXXXXX)
taskset -c "$cpu" python3 -B -m experiments.stage197.tdtruth \
  --td-root "$td" --license-dir "$license_dir" --out "$run/samples"
taskset -c "$cpu" python3 -B -m experiments.stage197.tdtruth.readback \
  --samples "$run/samples" --out "$run/results"
```

[采集入口](__main__.py)每个样本在 120 秒内完成[整套命令](flow.tcl)。`--inspect` 只收第一份，不能替代完整结果。
[独立读取器](readback.py)只读实交文件和日志，另起隔离进程，不挂载 TD 或许可。
查看 `results/report.json` 的 `samples`、`same_net_reports`、`same_delays`、`exact_route`、`rejected` 和 `restored`。
失败看 `results/diagnostics.log` 和对应目录的 `sample.json`、`td.log`。依据及未测边界见[报告](../../../docs/stage-197-truth.md)。
