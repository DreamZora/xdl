# 串口监视器的实际 98 个出口候选如何归并为 88 个逻辑函数？

2027-01-02 UTC · 起点 `c413e0f1d` · EG4S20NG88 / NA · TD 2026.2_SP1 · Xumi [`b8f04b7f`](https://github.com/DreamZora/xumi/actions/runs/53313691404) · [实际接线](../README.md)

先登记，再采集。同一串口 `timing-23` 已用于前期读取，不计盲测。只以自有用户物理设计中的字段作为待编码设计，禁止根据其 TD 位流或未知差分补码。普通终端已由[接线底账](../ledger.py)冻结；本组实现原有布局上的表方程，不改网格接线、不认为 Xumi 已能从源工程独立产生这一放置。

- **功能清点。** 按原始 PNL，一个逻辑块内有 M、L 各两个物理片位。此布局 25 片 M、26 片 L 有明确的逻辑表，另有三片只有寄存控制。M 有 47 张四输入表，包括 10 组 `MSFXMUX:ON` 的双表；L 有 102 张，组成 51 个 FUNC5。按实际输出应有 27 个 M 单表、10 个 M 双表、51 个 L 函数。把两路相同信号当作同一个脚会漏掉其中一条物理接线。保留所有 329 个实际表输入以及 M 双表的 10 个 MI 选择，逐个对照输入名称、位序和控制。按芯片真实声明分开逻辑与算术；这里没有 RIPPLE 声明，不臆造物理进位。仅清点其他串口布局是否有专线。借表由接线处理，不得再次分配。
- **选择与校准。** [UG301 v1.5 §20](../../../../../docs/studies/fabric-eg4-yadan.md)列出两个 M 表、两路辅助输出及 `MSFXMUX` 是否使用 FX，不能据此推断 MI 极性。用[两列双寄存器探针](../../../tdcarry/selector.md)的 z0、z1 单改公开属性，保持所有接线、表值与其它属性，分别检查 OFF、ON、撤回、普通取数与 FX 的交叉耦合。以首列校准，另一列验证。只有受控变化吻合且位置在原字段外，才交给配置包。若同一条件下不变，保留无效反例并另取排除目标的串口其他布局复查。L 复用[独立的模式校准](../../../tdcarry/modes/README.md)。M 双表用 A0…D0、A1…D1、MI0 九脚建模，MI0 为零时取第一表为候选；对照另一路极性，不宣称器件数字模型已独立认证。
- **真值及读回。** 真值位置只用[既有校准](../../../tdhalves/README.md)，普通表达式用两种独立方法计算。对未连地址脚，必须验证两个余因子相同。由实际传输全部帧和 CRC 恢复所有 149 × 16 个已声明位和已证选择，再核对每个函数全部行。错 F/G、交换同值的 A0/A1 接脚、漏输入、错选择、漏零、互相覆盖、漏声明、带合法帧校验的单行翻转及恢复均需受控拒绝。按[上游未使用字段和同码风险](../../../../../docs/studies/pir-regressions.md)分别保留未证选择和响应不足。变更时同时检查接线、贡献地址和绝对值，不能只比较镜像差集。
- **交接。** 私有 `functions.json` 以 `schema=1,target="yadan_monitor/timing-23"` 标识，`functions` 按 `xXyYzZqN` 的物理片和通道命名。每项 `inputs` 为 ledger 的 id，`output` 为对应的 f 或 fx 导体（未引出的本地输入也保留），`truth` 为按输入行升序排列的 0/1 字符串，首项输入为最低位，`writes` 为物理位置和值的列表。控制若在一片中共享，只在首个通道声明。表及原设计不入库。导线、状态与模式核对互不抵扣。

### 独立原生函数图

按 `14e0ec4f0` 的接口保留 339 个物理输入和原始的 6,064 个逻辑地址。另在同一编制包生成 88 个布尔出口的独立电路。M 的 10 个辅助输出在这个布局中两组 A…D 由相同的四个网络驱动；只有复核八个物理接收脚和各自来源后，才允许原生局部函数的两张子表共享四个逻辑输入。原始双表仍按 512 行逐一检验，另查同网约束下的 32 行。局部图预期有 299 个输入端口和 88 个输出端口。

在原有脚序和固定功能约束下，把模式、函数和地址映射到对应站点。每个出口独立，不能用传输模板、伪造串联或只在边缘焊盘写入来冒充逻辑。若首个精确匹配失败，留存首差；重新组织等价方程后再以原完整判据判断。对生成的镜像核全部 2,497 个位置，按实际单元、布点与连线复算所有可达行，断开必要连接或反写位置应拒绝，撤回应恢复。此局部图不含寄存器与导线开关，不能代替与接线合图的独立核对。

## 在许可内的同机环境复验

Linux、Python 3.11+、Bubblewrap、util-linux。ARCHIVE 是主机原始 through197 归档，TD 和 LICENSE_DIR 为已授权安装与许可目录。需要[原生交付套件](../README.md)、`serial-inventory-2/data/ledger.json`、训练与异址双寄存器第二组、L 模式单改校准、M0 位置与其他表的独立校准及 94 份监视器原始布局；具体挂载见[入口](__main__.py)。不要在已有结果上重写，先为 NEW 选一个不重复的代号。所有输出在同一私有归档下，原件不入库。

```bash
export ARCHIVE TD LICENSE_DIR
set -eu
umask 077
root="$ARCHIVE/tdcarry/serial-logic-$NEW"
serial=(taskset -c 3 python3 -B -m experiments.stage197.tdroutes.serial.logic --archive "$ARCHIVE")
"${serial[@]}" --out "$root-controls" probes
bash experiments/stage197/tdroutes/serial/logic/capture.sh "$root-controls" "$root-collected"
"${serial[@]}" --out "$root-calibrated" calibrate --inputs "$root-controls" --captured "$root-collected"
"${serial[@]}" --out "$root-plan" plan --calibrated "$root-calibrated"
"${serial[@]}" --out "$root-window" window --prepared "$root-plan"
"${serial[@]}" --out "$root-built" produce --prepared "$root-window"
"${serial[@]}" --out "$root-check" audit --calibrated "$root-calibrated" \
    --prepared "$root-plan" --production "$root-built"
```

`capture.sh` 持 `.td-session.lock`，只在离线环境通过 TD 用户接口重载四个探针的六种状态，不挂设备。控制输入由 `2c74e912d` 产生。其余动作均不执行厂家程序。`plan/data/functions.json` 中坐标、接脚、布尔真值和写入只留在主机。`window` 接收函数而不是目标镜像，`produce` 只收到程序和库、函数电路、显式引脚与器件声明或编制包。`audit` 才读取原始目标传输，并在独立环境重做方程与位址检查。结果见[逻辑报告](../../../../../docs/stage-194-eg4-serial-logic.md)。
