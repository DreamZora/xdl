# 单一设计同时生成时钟分配、异步断言和两级复位释放

2027-01-02 UTC · 起点 `a636afb1`。交叉验证[当前异步释放语义](../../../docs/stage-190-reset.md)和[实际分频灯时钟](systems.md)。不再只检查同一片的两个采样位。按[上游有效沿及复位优先级反例](../../../docs/studies/pir-regressions.md)，保持 14 个片内 CLK 和一个输出垫时钟，检查同一次物理交付中状态位的选择、原始和本地复位来源，不用频率或二态末值替代采样。

- 用原灯默认种子 1 的实际 Q 连接确定 23 个计数位、灯状态以及两级释放位置。每个计数和灯状态有各自的直接 D 观测脚，不生成计数加法和反馈函数。P50 异步低有效输入仅驱动两个高置位同步触发器；首级 D 接常零，次级 D 接首级 Q。其余 24 位高有效复位由次级 Q 驱动，灯的 Q 另经垫内输出寄存器送至 P23。分别核实原始时钟端点、网号、位号、位置、级数和输出寄存器实际模式，不能从 `#reg` 计数外推。垫专有位没有校准，独立列出，不将观察码当作该垫的位值。
- 目标字段从 x1y56 的显式训练、五组表位移与本轮已封存的时钟组构造；不使用目标传输反算。每片核对共享三位（时钟极性、SR 同异步、SR 极性），每个实际片内 Q 核对复位值，不能为未用的寄存器补值，不假设有实际 CE 信号。预期 14 × 3 + 26 = 68 个显式寄存器字段和 52 个时钟位互不干扰。六份前述换轨使用同一编制包。用独立参考查 120 个绝对值，核对整组主帧差和撤回；另改一个复位值、分属两片的两个复位值、末级寄存器的值并恢复，在保持其余字段的 TD 正常重载上检查。
- 原生时钟分配和位控制须在同一份交付内。拒绝用原始按键接业务位、提前一级解除、互换链路、共享控制相反、移除第二级、错误极性、重复位及碰撞；用正确 CRC 但错误复位值检验独立读取。除配对真实接线外，通过事件序列核实停钟断言、第二有效沿、首次业务沿及撤回。未有依据的物理设置、未接入逻辑、具体时延和上电初值保持缺项，不能将配置编码表当成完整数字模型。

## P23 不是再打一拍

查看第一次往返的实际引脚后，首条中的“灯的 Q 另经垫内输出寄存器”需要更精确：垫内的 D 是 `!lit`，CE 是 `tick`，和片内 `lit` 同沿更新，不是 Q 直接接 D。原灯只在 `tick` 时翻转，二者的共同初态为零。因此复位后两个物理副本每拍相同；只断开 CE、漏反相或把更新改成 `next pad = lit` 都会造成可见错误。对照沿用位 0…22 的直接 D 输入，另给 `tick`。灯状态和垫的下一拍各用原方程，预期一条异或和一条反相、垫内高有效使能。以现有固定功能描述局部方程，观察模式不为两张表或垫分配未校准的位值；报告不把这两处算入已生成的表项。

改复位值选计数位 0、0 和 22、22 单独、恢复；同一编制包按 `-P INIT=1`、`4194305`、`4194304`、`0`。不改变灯、按键、垫、极性、同域控制或同步器。单处改动都应只影响对应状态的一个复位值。

## 复跑

沿用[灯的时钟试验](systems.md)的私有目录和 `11df2ab2` 原生构建。ORIGINAL 是[位置试验](../tddata/sites.md)记录的 `tddata` 校准目录，含 `labels`、`package/inventory` 与 `train-7e3453f5`，CONTROLS 为[首次 28 份训练](README.md)的 `training.json`。生产只使用既有用户 PNL 分配状态的观察位置，独立校准确定地址，不读取目标传输。

```bash
registers=(python3 -B -m experiments.stage197.tdclock.registers --kit "$KIT"
    --original "$ORIGINAL" --stable "$PRIVATE/stable" --controls "$CONTROLS"
    --clock "$PRIVATE/production")
"${registers[@]}" generate --out "$PRIVATE/state"
"${registers[@]}" compare --production "$PRIVATE/state" --history "$HISTORY" --out "$PRIVATE/reset-inputs"
"${encode[@]}" --inputs "$PRIVATE/reset-inputs/inputs" --out "$PRIVATE/reset-load"
"${registers[@]}" audit --production "$PRIVATE/state" --moves "$PRIVATE/route-load" \
    --edits "$PRIVATE/reset-load" --out "$PRIVATE/reset-read"
python3 -B -m experiments.stage197.tdclock.state_events --kit "$KIT" \
    --production "$PRIVATE/state" --out "$PRIVATE/reset-events"
```

查看 [`4936de30` 生成范围](evidence/72ced3c7/inventory.json)、[`72ced3c7` 每稿核对](evidence/72ced3c7/report.json)和[`9b9761e7` 四组事件](evidence/9b9761e7/report.json)。事件只验证受测设计的数字行为，不是从镜像恢复的独立硅模型。
