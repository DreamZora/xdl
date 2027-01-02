# 同一根 P34 换全局时钟通道

2027-01-02 UTC · 基线 `95010aba`。在 [156 份整机和 40 份单站点时钟](../../../docs/stage-194-eg4-clock.md#4406-个端点名称带-clk-的线也能传数据)中，当 TD 使用第 3 路而不是第 0 路时，是什么字段在变？目前两组的电路不同，不能直接比较。沿用[时钟极性、相同频率与真实硬件来源](../../../docs/studies/pir-regressions.md)及[重载 DRC 的限制](../tdroutes/README.md#仅复核传输不冒充-drc)。

- 固定物理双寄存器，位置为 x2y3、x3y2、x19y30 的四个片内站点，均已在原 54 份许可对照的实际时钟网中见到第 3 路分配。每份用 0、63 两组控制。仅取先前第一组的 x2y3z0、0 试重载；先证明不动路线可完整恢复主帧，才能使用差分。不拼接位流。
- 从实际 P34 到同一片 CLK 的连通路径，包括共同前缀、时钟脊、区域和叶子。原始双寄存器由 TD 自行放置和布线。若为第 0 路，从 54 份校准的实际同一终端找出已见第 3 路路径，只换 PNL 的物理导体，不改原语、逻辑 `global_clk`、端点、任何其他网或属性。保留同一份原 ADC，仍按 TD 正常读入、写出 PNL 和 bitgen 验证。缺少唯一路线、与别的网冲突、工具改线或未能恢复时保留失败。这里只核实生成的数据，不把 PNL 重载计作 DRC、STA 或上板。
- 比较 1,259 个主帧的全部位值、接脚和模式；两种控制下必须是同一位置的同一组变化。跨坐标核对哪些变化只与时钟树上游相关，哪些随块移动，哪些与片号或半块有关。用单站点的真实时钟控制验证改变沿仍只影响原先六个位。若发现可分离的选择，冻结后再选新位置检验其他布局；不把未知外围置零当作已测设置。

## 第一次只重载、不换轨

按[既有 TD 传输入口](../tdroutes/README.md#复跑投影和同路径对照)使用 Bash，`PRIVATE` 是新的私有目标目录，`PILOT` 等为原 54 份布局。校准依赖与[接线分组](../tdroutes/tiles.md)一致：

```bash
lanes=(python3 -B -m experiments.stage197.tdclock.lanes)
old=(--initial "$PRIVATE/initial" --training "$PILOT" "$OTHERS" "$RESERVE" "$FRESH")
"${lanes[@]}" collect --group initial "${td[@]}" --out "$PRIVATE/initial"
"${encode[@]}" --inputs "$PRIVATE/initial/x2y3z0/0/td/design.pnl" --out "$PRIVATE/reload"
"${lanes[@]}" check "${old[@]}" --transfers "$PRIVATE/reload" --out "$PRIVATE/first-read"
```

[首次失败](evidence/9fdb0c4f/report.json)：12 段时钟接线相同，1,259 帧变化为零，但同一缓冲器在重新导出时从位置内的偏移 2 移到 0。此处未通过完整原件检查。不能因位值一致就从接口中删掉位置要求。下一次将时钟缓冲器的位置明确写入 ADC 后先检查原件能否往返；如不行，另以同一缓冲端点的显式物理约束从合成开始重做对照。任一项仍不满足，不进入换轨判定。

### 位置约束未解决重载

只在 ADC 增加 `set_inst_assignment {spine} {location = x15y1z2;}`，TD 接受命令，重新导出位置仍从 2 变成 0，[主帧仍无差异](evidence/104aaba9/report.json)。反过来，从 RTL 开始按 `collect --group fixed` 指定重载时的位置 0，TD 虽返回成功但实际报告 PHY-5024，忽略无效位置，仍落在 2。该控制未通过，不能用来比较换轨。

### 保留原失败，另用实际的无缓冲实例时钟网

按本机 SWUG105（2026.08）§4.6.15 对实际网名 `clk_dup_1` 指定 `set_clock_route_enforce`，区别于早先用端口名 `clk` 的控制。寄存器、输入焊盘、频率和复位仍与前述双寄存器相同；只改时钟接入，去掉显式 BUFG，不使用两个时钟原语相减来判别配置。要求实际经全局钟、无严重警告、实体位置和全部主帧都能原样往返。若该网无法被约束，先保留原件，再考虑由正常 RTL 提升至全局钟的设计。所有非同组样本不得混用。

`collect --group routed` 使用编译后真实网名，工具仍返回 0、写出了镜像，但报告 PHY-8084 与 RTCLK-5079，时钟资源为 0。要查运行日志和实际接线；不能只看返回码或产物存在。

### 无显式缓冲的正常综合

为避免显式时钟原语位置被重载改变，改用同一 P34 的双寄存器行为 RTL，关闭输入吸收，不强制时钟布线。以普通工程的实际位置和时钟网判断是否已分配全局钟。若负载仍不足以进入全局网络，另看已在前轮使用全局网且没有显式缓冲的灯电路，选种子 11 的默认手写灯为基准。不得用两种电路的镜像互相作差。任何修改时钟轨号的比较仍必须先证明同一份原始接线可无损往返。

`collect --group unpacked` 由普通 RTL 产生两只寄存器，关闭输入输出吸收。观察到 TD 将时钟提升为全局网络，选择第 0 路，无独立 GCLK 实例。先用 `--inputs "$PRIVATE/unpacked/pair/td/design.pnl"` 作原样重载，使用下列命令核对：

```bash
"${lanes[@]}" identity --original "$PRIVATE/unpacked" --reload "$PRIVATE/unpacked-reload" \
    --out "$PRIVATE/round-trip"
```

两个接收端最初被放置在 x1y42z1、x1y40z2，既有校准没有到达这两个端点的另一路径。另做 `collect --group placed`：约束门级寄存器 `value_reg[0]`、`value_reg[1]` 到 x2y3z1、x2y3z2。检查实际资源位置，不能用仅返回零的流程接替未命中的约束。若成立，只在两个接收端的完整往返核对无差异后再比较轨道。

### 统一采用自动提升时钟的双实例对照

[自选位置](evidence/8c662a09/unpacked.json) 16 条边和[明确放置](evidence/8c662a09/placed.json) 15 条边均实现 PNL、位置、1,259 帧一致，未混用显式 GCLK 的原件。下一步用同一行为设计，依次在 x2y3、x3y2 和 x19y30 把两个寄存器放到 z1、z2。另验 z0、z3，分清选择在半块还是片内生效。只用原 54 份校准中查到的第 3 路有效边，同一目标从第 0 路转至第 3 路。保留原样、两组同时改变、仅第一组或仅第二组改变及恢复。分别检查：

- 只有两个接收端、位置和上升沿不变；每条路径都回到同一 P34，任一支路必须从头到尾使用同一轨号，其他所有网不动。若 TD 不接受分叉至两种轨号的连接，不将其录为通过。
- 以原样传输为基准，单换的两套变化要能解释双换。对每个位置按四种组合区分仅一半、任一半、两半都换才有的值以及其他条件。不把两个半块共用的变化简单异或。先用 x2y3 原组检验路径和传输是否可行，再运行其他五组。所有位置的固定位、移动位和未决情况单列，禁止用这些观察直接推断启动或模拟性质。

### 初次分支实验

地点 x2y3、z1 与 z2。依次只换前一片、只换后一片、两片同换，与原稿相比的位变更分别为 10、10、20。按“仅 M、仅 L、两片”三种变化是否出现编码：101、011 各 4 位，两片都换才触发的 001 有 6 位，任一片改换就触发的 111 有 6 位。验证下一组的假设：同一位置切换 z0 与 z3 不改变上述集合；同列位置的共享要求一致。不同列、不同上下半区的变化不假定完全相同。只有在多个位置受控对照后才考虑共享的物理归属。

```bash
paths=(--initial "$PRIVATE/placed" --training "$PILOT" "$OTHERS" "$RESERVE" "$FRESH")
"${lanes[@]}" variants "${paths[@]}" --out "$PRIVATE/split"
"${encode[@]}" --inputs "$PRIVATE/split/inputs" --out "$PRIVATE/split-load"
"${lanes[@]}" variants "${paths[@]}" --transfers "$PRIVATE/split-load" --out "$PRIVATE/split-check"
"${lanes[@]}" collect --group pairs "${td[@]}" --out "$PRIVATE/others"
```

数字掩码 0、1、2、3、4 表示原稿、仅 M、仅 L、两片、恢复。没有用更改 TD 安装、原语模型或时钟接入脚的方式来换轨。

继续采集时，保留首组，另建空目录，仅重载其余五组：

```bash
"${lanes[@]}" variants "${paths[@]}" --more "$PRIVATE/others" --out "$PRIVATE/next"
mkdir "$PRIVATE/pairs"
cp "$PRIVATE/next/inputs/"x* "$PRIVATE/pairs/"
"${encode[@]}" --inputs "$PRIVATE/pairs" --out "$PRIVATE/next-load"
"${lanes[@]}" variants "${paths[@]}" --more "$PRIVATE/others" \
    --transfers "$PRIVATE/split-load" "$PRIVATE/next-load" --out "$PRIVATE/merged"
```

用 `same_half_fields` 检验相同块的两对片号，用 `shared` 检验相同条件在不同位置是否仍指向同一位。只有第一项通过时，才可以把一对的位置条件用于另一对。轨道变更数不能推出实际延迟。

## 从单侧校准生成两条共用时钟轨道

2027-01-02 UTC · 起点 `989fabf7`。沿用上述已完整重载的双实例，校准时每个坐标只读 z1、z2（12 组）的四个不同状态，另一个进程读取 z0、z3（03 组）及撤回控制。后者是已见位置的交叉复核。只从四种切换响应提取共用和独立字段，生成同一坐标一份器件数据。不得把完整参考文件或任一状态的地址列表作为生产镜像准备。原生工具只读被选择的设备和接脚。

- 按拓扑将两个共享主干声明为 P34 的两条有向分支；两组独立叶子可以选任一条分支。一处选择必须只改变其对应的四位。任一用户改用第三轨时启用该干线，最后一处离开第零轨才释放原干线；实际位置按测得的集合，不用位数代替。观察包使用轨道未使用时的观测值作为局部初始值，不猜硅默认值。原始工程中寄存器的数据和复位功能不在本次专线观察边界；Xumi 直接驱动两个寄存器的真实时钟脚，两个数据脚由观测端点直接给出。
- 每处固定同一份支持两路的器件图与程序，使用接脚选择不同的外部请求；在无专用路径偏好参数时，使用同图中物理控制端的去向约束，不能直接传入选中位值。必须从字节独立恢复所选时钟轨、真实开关、共享干线的撤销与两个 CLK 接收端。用每一组的原稿、单换、双换、恢复共 15 份检查新程序，逐位置比较 20 位以及相对原稿的全部 1,259 个主帧差分。故意漏接一条主干、交换一位和损坏校验，保留失败和恢复。缺少真实延迟不得签核。

使用[工程禁用开关](../../stage188/disabled.md)让各接收端只能选择未禁用的入口。只给单次生产程序挂载 [mesh.xum](mesh.xum)、该处的设备声明和这一稿的约束。生产时看不到 TD 或之前的输出。只在验收进程中从另一对片的接线与字节提取独立对照；不读校准样本和预测表。两条主干是可观测的切换组，不把每个写入指派给特定晶体管。沿用前述目录，`KIT` 是对应修订的 Actions 包，`REVISION` 为完整提交号：

```bash
umask 077
python3 -B -m experiments.stage197.tdclock.mesh --kit "$KIT" --revision "$REVISION" \
    --primary "$PRIVATE/split-load" --rest "$PRIVATE/next-load" --out "$PRIVATE/mesh"
```
