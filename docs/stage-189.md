# 第 189 阶段：逐端点检查布线后的时钟与数据

[单寄存器样例](../experiments/stage189/sample/one.xum)把输入送到上升沿寄存器，输出在下降沿受检。在样例的 100 MHz 时钟上，输入建立有 10000 ps，输出建立只有 5000 ps。慢角输出还要扣除最迟时钟到达 18 ps、时钟到 Q 的 25 ps、输出支路 19 ps 与外部 100 ps。因此独立预期为 **4838 ps**，不能用整个周期得出 9838 ps。

在仓库根，使用支持具名器件描述的候选程序，输出目录须不存在：

```sh
sample=experiments/stage189/sample
xumi implement "$sample/one.xum" --device-data "$sample" --pins "$sample/pins.json" \
  --opt timing-2 --out target/clock-sample
```

交付的 `report.json` 中，先查 `timing_analysis.scenarios`。原有 `timing_analysis.paths` 和 `coverage` 仍是单个理想参考下的最大时延估计，不能当作多角通过依据。示例有独立的场景表，未给前者另填一张估计表。`signoff=not_verified` 不因场景结果改变。

| `scenarios.status` | 如何处理 |
| --- | --- |
| `met` | 已声明场景下，适用检查有完整数据且均非负。仍要核对模型来源、设计功能和镜像 |
| `violated` | 在各角的 `checks` 查负裕量，按路径中的路由、发射单元和接收脚定位 |
| `incomplete` | 先看各行 `missing`，补足实际必需的弧、参考关系或约束。已知的负裕量仍保留 |
| `not_applicable` | 无动态检查，例如常量输出。不能据此声称达到某个时钟频率 |

无场景表时，旧包只提供原报告。存在动态路径或时钟树却没有早、晚数据，不能给九档提供可比较的时序目标。实际时钟轨冲突、错 bank 或 PLL 参数不合法是物理拒绝条件，未要求优化也不得放过。

## 由物理脚和开关取得延迟

[器件描述](../experiments/stage189/sample/device.toml)的 `[scenarios]` 与 `[modes]` 同级。`source` 标明资料来源。每个 `corners.<角名>` 是独立完整表，缺项不能拿另一角、旧估计或零补齐。具名开关按本次图的源线与邻接索引重绑，在每个真实接收脚反向还原路径。扇出支路不能串加，重汇合时分别保留最迟、最早和缺项见证。

- `switches.<开关>`、`cells.<模式>.comb.<输入>.<输出>`、`tcq.<输出>` 和条件弧的 `delay_ps` 以正整数 ps 声明。完整延迟用 `[最小, 最大]`，前者不得大于后者；只有一侧数据时分别用 `{min=6}` 或 `{max=17}`。外部焊盘用 `PAD`。同功能的不同站点可选择不同模式，不能按逻辑功能名共用一张表。
- `setup.<数据脚>`、`hold.<数据脚>`、`recovery.<异步脚>`、`removal.<异步脚>` 是有符号整数；`pulse.<时钟脚>` 是非负的最小高、低电平持续时间。键是**物理名**。例如样例把 `CLK` 当数据脚，接收时钟的脚名是 `trigger`。
- `clock_edges` 的静态条件只覆盖一个开关的指定**输出沿**。在已选单元与开关的真实配置中读取 `bit`，值与 `value` 匹配才采用 `delay_ps`；经过反相开关要翻转沿。另一沿继续查默认表。缺默认上升弧不能因下降弧成立而忽略寄存器。[预登记反例及上游修复](../experiments/stage189/README.md#上游失效与时钟专项)。
- 设计主钟与 I/O 窗口来自同一 Timing IR。异步复位的释放窗口单独写在 [引脚文件](../experiments/stage189/sample/pins.json) 的 `clock_plan.releases`，例如 `{"rst":{"clock":"clk","rising":true,"min_ps":10,"max_ps":30}}`。这是相对上升参考沿的到达时间；高有效复位自身的释放是下降沿。要求真实直连的异步脚，不能把同步复位预算当作恢复和移除。

存储端口按实际接收脚分别套用时钟插入延迟。双口的读地址、读使能和读数据发射用读钟，写地址、数据、掩码与写使能用写钟；共享主钟名不代表两条支路同延迟。负沿写模式要取写脚的下降沿时延。单口模式则查共享的时钟脚。

### 如果只知道最大延迟

在[样例](../experiments/stage189/sample/device.toml)的 `[scenarios.corners.slow]` 下，只改输入开关：

```toml
switches = {tree = [2, 6], entry = {max = 17}, exit = [3, 10]}
```

去掉上面命令中的 `--opt timing-2`，指定一个新的输出目录。镜像仍为 `0f`，慢角输入建立裕量仍为 9869 ps，输入保持的 `slack_ps` 为 `null`，其余十项不变。运行 `xumi device inspect "$sample" --switch entry` 查原始 `corners.slow.delay_ps`。已布线的 `routes_ps` 和时钟的 `rise_ps`、`fall_ps` 按早、晚顺序列值；单侧未知为相应位置的 `null`，两侧全缺仍报告 `null`。

- 声明 `{max=17}` 不代表另一界为 0 或 17。仅有早界时反过来写 `{min=6}`。两侧都不知道，省略该弧。单元素数组、空表和混写两键均拒绝。此前只接受二元数组的程序会在编制或重读新声明时拒绝，不会误当完整模型。
- 串联每一段、同次使用的主备每一路，必须都具备本次计算需要的一侧。已选条件弧不从默认弧借另一界；未选中的沿仍看原表。发射与捕获的计算方向相反，不能一概把“缺早界”当成“缺保持”。
- [九档](stage-185-hardware.md)会淘汰使用不完整路径的候选；若无其他合格方案则拒绝发布。补回 `[6, 17]` 后按原命令复测，应恢复十二项。查[逐项判据](../experiments/stage189/README.md#追加判据分别缺少早界或晚界)。

### 逐项复算

设周期为 P，发射参考到下一个有效捕获沿为 Δ。相同沿时 Δ=P；上升到下降取高脉宽，下降到上升取低脉宽。L、C 为发射和捕获时钟的插入延迟；D 含时钟到 Q、数据路径与 I/O 窗口，外部参考点本身不另加片内时钟延迟。

- 建立：`Δ + C早 − L晚 − D晚 − setup`。恢复使用同样的时间方向，改查 recovery。
- 保持：`P − Δ + L早 + D早 − C晚 − hold`。移除改查 removal。输出最小预算按原符号相加。
- 高脉宽：`高电平间隔 + 下降沿早到 − 上升沿晚到 − 最小高脉宽`。低脉宽交换两沿。共用干线按保守早晚界计算，不做公共路径悲观量消除。
- `worst_known` 给出最差已知裕量和对应角，覆盖不完整时不能据此判过。`corners.<角>.domains` 分时钟和检查项报告最差裕量、限制目标与负裕量总和，同一接收脚取最差一次。优化目标按角、时钟、逻辑接收端点、脚、检查与沿分组，不用路由下标标识。建立和恢复以 Δ 作正参考；保持和移除用 `hold_scale_ps`，脉宽用 `pulse_scale_ps`。两个尺度须预先给正值，不能放宽硬约束。精确分数以字符串保留。

## 时钟网络与控制

在 `scenarios.network` 中，`banks` 关联实际可作时钟的封装脚和 bank。`tracks` 可描述全局、区域、局部、专用四类轨道。每项列出实际开关、容量，按需限定来源 bank、接收区域和模式。同一逻辑网的扇出只占一份，不同主钟即使同频也各占一份。标为时钟轨的开关不能用于普通数据。限制来自这些集合，不从轨道名称推断。

`controllers` 将模式绑定到实际选中的输出开关。每个控制器列出可用来源、是否能动态切换、是否限同 bank、能否门控和切换所需最小复位时间。参考脚频率来自 `clock_plan.references_hz`，不以待满足的输出频率反推输入。使用 PLL 时，先[按反馈位置检查内部频率](#相同的输出频率不同的内部频率)，再逐路对照允许区间、逻辑主钟频率与升降沿占周期的分数。

每个控制器的事件按独立时间基准 `at_ps` 严格递增。不同控制器可在同一时刻失去参考，各自按本身的合同检查，不能借用另一控制器的锁定状态。`source` 指物理参考脚；`present` 指参考已稳定可用。`reset`、`enable` 为逻辑有效值。`acquired` 是外部提供的锁定观察，不推算 PLL 的模拟锁定时间。检查每步的 `expect_locked`（无 PLL 时省略）、`expect_valid`。参考中断时 `loss="retain"` 保留锁定位，`"clear"` 清除；二者均停止认可有效输出。需要复位的换源必须在已进入复位后进行，释放时须达到最小时长且输入已稳定。门控停止输出不等于撤销锁定。

### 相同的输出频率，不同的内部频率

在[单寄存器样例](../experiments/stage189/sample/device.toml)副本中，把控制器的 `outputs` 和整段 `pll` 换成[后分频样例](../experiments/stage189/post-divider.toml)，保留两个时序角。运行相同的 `implement` 命令。参考和输出都是 100 MHz；中间有一个共用后分频器，之后才是各路输出计数器：

```toml
post_divider = {divide = 2, divide_range = [1, 4], max_hz = 4000000000}
feedback = {counter = "tree"}
```

设鉴相频率为 `PFD = 参考频率 / input_divide`，M 为 `multiply`，O 为 `post_divider.divide`，C 为各输出的 `divide`。未声明后分频器时按 O=1 计算，旧包和报告不添加后分频字段。

| `feedback` | VCO 频率 | 哪条支路必须实际连接 |
| --- | --- | --- |
| `"internal"` | PFD × M | 内部反馈，不指定输出 |
| `{tap="tree"}` | PFD × M | 专用反馈抽头要求 tree 已用，不把输出计数器的除数计入环路 |
| `"post_divider"` | PFD × M × O | 反馈取自共用后分频器之后、各输出之前；必须声明后分频器 |
| `{counter="tree"}` | PFD × M × O × Cfb | tree 已用，Cfb 直接取它的 C，不另写一份除数 |

检查 VCO 后，共用频率 `FPLL = VCO / O`，每路输出 `Fout = FPLL / C`。后分频器的 `divide_range` 是正整数闭区间，`max_hz` 是必需的正上限；另有下限时加 `min_hz`。在 `timing_analysis.scenarios.network.controllers.unit.sources.1` 查 `pfd_hz`、`vco_hz`、`post_hz` 与 `outputs.tree.hz`。报告以 Hz 给出精确分数，另列实际用到的 `post_divide`、`feedback_divide`。

本例 N=M=1，O=2，Cfb=C=20。VCO 为 4 GHz，共用频率为 2 GHz。只改 O=1 时输出未变，但 VCO 降至 2 GHz，低于 2.2 GHz。再把 C 改为 41，VCO 合格，后分频输出却为 4.1 GHz，超过 4 GHz。两种设置都不能交付，即使不选优化档也一样。切回原设置应恢复镜像 `0f` 和两角十二项。

公式及频率窗口出自 [Ti60 v3.7 第 47 页](https://www.efinixinc.com/docs/titanium60-ds-v3.7.pdf#page=47)和[表 62](https://www.efinixinc.com/docs/titanium60-ds-v3.7.pdf#page=74)。[预登记](../experiments/stage189/README.md#追加判据后分频和输出计数器反馈)列明乘积限制的资料矛盾。后分频和反馈是本题的固定器件关系，镜像仅配置三条通路和寄存器。本例不证明 Ti60 支持这些计数值、实际连接、速度级或位流。

[Actions 53197877529](https://github.com/DreamZora/xumi/actions/runs/53197877529/job/164737999063) 在 Xumi 0.1.0-alpha.1 [`cab27a1a`](https://github.com/DreamZora/xumi/tree/cab27a1a4b8448dc18a4487313480dfc8fe42d07702b5393f436dde736146f92) 上复核：

- [原生命令](../tests/fabric_scenarios_cli.rs)在无选档、`area-3`、`balanced-2`、`timing-1` 四种请求下都拒绝 2 GHz、6 GHz 的 VCO 和 4.1 GHz 的后分频输出，共 12 次，均未发布。后分频 4 GHz 上界合格。撤回到 2 GHz 后在同一位置交付 `0f`，报告与首次成功一致，独立回放依次读出 1、1、0、1。
- [双输出](../tests/fabric_scenarios.rs)在四个反馈位置均可达到同一 4 GHz VCO。取 capture 输出反馈后，只把 launch 除数从 20 改成 10，launch 升至 200 MHz；只把 capture 除数从 20 改成 25，launch 升至 125 MHz。两次均因 launch 不再符合 100 MHz 预算被拒。引用未启用计数器也不能交付。

### 备用脚必须接到控制器的独立输入

`sources` 只列允许的来源。主钟使用实际布线；对事件中会选到的其他脚，还要在器件描述中绑定从时钟站点到控制器专用输入的有向路径。例如[单字节扩展测试](../tests/fabric_scenarios_cli.rs)里的第二参考脚：

```toml
[scenarios.network.controllers.unit.inputs."4"]
site = "auxiliary"
terminal = "mux_b"
switches = ["backup"]
```

`auxiliary` 是绑定到封装脚 4 的时钟站点。`mux_b` 是器件线表里与主钟隔离的硬接输入端，不能把备用脚接到主钟已经驱动的线上。`switches` 从站点输出开始按顺序列出实际开关，至少一条；专用硬连线可用常通开关。完整路径必须无环、极性正确且满足目标 bank、区域和接收模式。备用站点和所有开关要求的值必须已经在候选配置中生效，例如由主控制器的使能位一起写入。事件只切换控制器，不改配置位。

一次实现内先合并实际启用的所有备用路径，再重新核对独占站点、线网、共享池和时钟轨。重复选择同一脚不重复占用。报告的 `network.controllers.<名>.sources.<脚>.connection` 给出实际站点、开关、终点和驱动网；`network.occupied` 是含备援的各池总占用，`backup_roots` 列出新增驱动线号。没有备用选择时不增加这些字段。

对每个接收脚，分别从主路径和各备用脚的 PAD 经其独立输入、共用控制器出口到接收端取早晚界。任一路缺弧都会影响覆盖；不能把主钟的结果套在另一条路上。备用入口额外需要 1..2 ps 时，样例慢角输出建立从 4838 降至 4836 ps。共同包络是保守边界，不模拟切换瞬间的模拟波形。

### 备用输入的验收判据

`f7b50455` 的切换夹具只有空闲备用脚，未接到控制器；该输入不能再作为可切换的正例。预登记的修正夹具从备用站点输出经两条实际开关到控制器独立输入。第一段由主配置同时使能，第二段常通。主支路和备用支路各需一个轨道份额，合计 2；主、备输入不能在控制器之前短接。

- 不换源时不要求启用备用路径。实际切换时，未声明入口、断线、错终点、单反相、开关配置缺位、备用站点与主布局资源冲突、共享池或轨道只剩一份，均须拒绝。
- 只补上所缺连接或配置即可恢复。重复选回同一备用源不能重复占用；即便某个候选需要的位未被其他对象写入，检查器也不能自行改写镜像才让它通过。
- 另从单字节样例增加输入与一条专用支路，使用实际 CLI 核对使能配置、候选拒绝、无半包与原位恢复。

## 从镜像独立复算两角

**同一镜像 `0f` 能产生达标、违例和缺项三种结果。** [Actions 53175711569](https://github.com/DreamZora/xumi/actions/runs/53175711569) 在 [Xumi a84bf3c4](https://github.com/DreamZora/xumi/tree/a84bf3c427f1fe512565ce5ab7a563bcdc8211f808b6efceff894fe8c35f15ca) 上以种子 1 隔离生产。独立读取器从镜像低四位恢复时钟、输入、输出开关和寄存器，逐位翻转均检出失效。OpenSTA 2.0.17 使用[手写早晚库与传播时钟](../experiments/stage189/sta/README.md)，不读取生产布局、到达时间或端点清单来生成预期。

正常的 `timing-2` 交付中，[两角 12 项裕量](../experiments/stage189/sta/evidence/53175711569/comparison.json)与 OpenSTA 及预登记手算值一致，单位 ps。快角的时钟早到延迟在 OpenSTA 逐段相加为 4.999 ps，Xumi 为 5 ps，相差 0.001 ps，低于预设 0.02 ps 容差。

| 角 | 上升沿插入，早 / 晚 | 输入建立 / 保持 | 输出建立 / 保持 | 高 / 低脉宽裕量 |
| --- | --- | --- | --- | --- |
| slow | 10 / 18 | 9869 / 38 | 4838 / 4997 | 4982 / 4952 |
| fast | 5 / 8 | 9885 / 41 | 4874 / 4985 | 4977 / 4967 |

- **半周期违例。** 只将输出最大外部延迟从 100 改为 4950 ps。两边都测得慢角输出建立 **−12 ps**，快角仍为 **24 ps**，其余十项不变。
- **缺保持弧。** 只删除快角 `sampled.D` 的保持弧。OpenSTA 在 `ff/D` 查不到最小延迟路径，Xumi 保留该检查并标为缺项，其余十一项不变。
- **恢复。** 两次故障均被 `timing-2` 拒绝。故障镜像由不指定档位的入口单独生成，分别标为 `violated`、`incomplete`。恢复数据后在原拒绝位置重新交付，镜像和原生报告与首份逐字节一致，OpenSTA 两角结果也全部恢复。

[完整原件](../experiments/stage189/sta/evidence/53175711569/sta189.tar.gz)中，`base`、`half`、`gap`、`restored` 各有两角的 `decoded.v`、Liberty、Tcl 和 `sta.log`。两个故障目录另含拒绝诊断；恢复交付在 `retry/bundle`。

## 证据边界

参阅[原始预期与恢复步骤](../experiments/stage189/README.md)、[逐端点测试](../tests/fabric_scenarios.rs)及[独立镜像回放](../tests/fabric_scenarios_cli.rs)。样例检查静态时序与声明的数字控制关系；不测模拟毛刺、锁定时延、抖动、硅上偏斜或板级电气行为。动态控制历史来自板级输入，未从设计内部的门控电路或运行时引脚波形重建。当前一个逻辑网的各支路必须共同满足同一个主钟约束；不同主钟之间不能仅凭频率相同推断相位关系。级联控制器和任意外部反馈路径未覆盖。

旧包的[最大时延记录](../experiments/fabric/timing.md)和[实际器件早晚覆盖](stage-189-coverage.md)分别查阅。单寄存器对照不能补齐 iCE40 的 `gio2CtrlBuf` 与 RAM 负沿写入检查、GateMate 的 IOES 和 RAM 时钟抽头延迟，也不能代替跨领域及保留工程验收。

## 按实际采样沿验收物理模式

在设计中用 `domain pipe = falling(clk) reset none`，在 [schema 2](stage-184-description.md) 的寄存器上明确写 `edge = "falling"`。同一位置可声明两种采样方式，但必须给出能区分它们的实际配置写入。设计与站点使用的沿不同时，不能用普通上升沿位置、反接数据、反接时钟线或另加流水替代。该变化不改变原上升沿键、旧包或 RAM 反沿写口的含义。

- 普通触发器、带异步控制的触发器、表内寄存器分别使用 `dff_falling`、如 `adff_high_0_falling`、`registered_table_falling`。组合表不含时钟。同步复位可选择 D 端逻辑或[独立控制脚](stage-190-reset.md#使能与同步复位直连)，异步复位必须走独立控制脚；同步释放两级都采用域内有效沿。
- 上升和下降发射的数据在同一时钟、同一捕获脚重汇时，也应分开保留。按 `launch_rising` 与 `capture_rising` 查实际沿。上升到下降看高脉冲，下降到上升看低脉冲，同沿用一周期。再逐路核对发射最迟、捕获最早的时钟到达，以及反向的保持检查。只有下降沿延迟时不能给上升沿填数。
- [双沿对照](../experiments/stage189/edges/README.md)在同一个可选位置分别使用两个单沿模式。它不是一个双沿触发器。时钟乘积硬块与存储读口仍要求各自已声明的有效沿；缺少相应模型就拒绝，不自动降低要求。

### 两种沿分别交付了什么

[Actions 53229151088](https://github.com/DreamZora/xumi/actions/runs/53229151088) 的 `249f833c` 通过映射、错沿拒绝、非等分波形和[热改稿](../tests/fabric_edges.rs)。一个真实文件上升沿→下降沿→撤回，器件索引保留，时序路径重新计算，三次均与新进程的网表、布局、字节、时序和选档相同。原始[异沿事件桥](../tests/fabric_async_reset.rs)的目的域收到六个上升沿仍未释放；两个下降沿后再等发送域两个有效沿才允许交付。

[双构建 53229413350](https://github.com/DreamZora/xumi/actions/runs/53229413350) 的 [`b775690e`](../experiments/stage189/edges/evidence/53229413350/revision.txt) 每套交付 36 份，覆盖两种沿、原始和编制数据、九种策略，另有[逐项故障和恢复](../experiments/stage189/edges/evidence/53229413350/edges.json)。10 次电平事件，两个镜像分别读出 `?111111000` 和 `???0001110`，问号是首次有效沿前未知。慢角下降沿输入建立余量 4,879 ps，输出建立 9,828 ps；快角输出保持仅 3 ps。快角改回原上升沿夹具的无条件延迟后，保持余量为 −15 ps，单独拉长慢角输出时建立余量为 −1 ps，均不能交付。这里是合成计时夹具，不把其数值用于 EG4 的[实际时钟对照](stage-194-eg4-clock.md)。
