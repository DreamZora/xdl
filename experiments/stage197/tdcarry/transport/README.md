# EG4 分频灯：让分段投影也经过完整的校验链

2027-01-02 UTC · 起点 `310d2fcd` · [七稿分别核过的 2,927 个位置](../joint.md) · [第 191 阶段传输声明](../../../../docs/stage-191.md) · [普通 TD 镜像的结构](../../../../docs/stage-197-frames.md)。这是已有放置、字段和独立读回基础上的协议试验，不是新盲题。只在获准的 TD 同机隔离环境比较。**不生成可下载的文件。**

## 先冻结可预测内容

[Project Tang 的器件记录](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/devices.json#L31-L44)和[主线写入器](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/libtang/src/Bitstream.cpp#L842-L894)给出 F0 的 QFN88 器件 ID、C7 的 1,259 × 488 字节、C8 的 1,152 字节、F1 的复位校验、EC 主帧数和 F7 结束块。版本与用户码 C1 的四字节由本试验显式选择，不能依赖厂家默认值。普通命令 CRC-16/UMTS 独立起算，首帧续算 EC，其余每帧从零起算。按[头部协议提案 #7](https://github.com/mmicko/prjtang/blob/ea17efdd105075a686df0dd9c3144986e2c52929/docs/architecture/bitstream_format.rst#L68-L104)分别核对拼接块体和带长度传输的 CRC-32/MPEG-2，头内两个校验最低位先写。

- [旧格式示例](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/docs/architecture/bitstream_format.rst#L33-L65)用 BG256 的 ID，还列出 C5；不能直接用作 NG88 的 C4。主线写入器另带 F5，锁定的 TD 七稿没有 F5。[上游寄存器默认值标为 TODO](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/libtang/include/Chip.hpp#L66-L71)。先从已有 36 份原始对照与七组改稿清点 C2、C3、CA、C4 与 C1 的变化，按设计、选项、种子、内容差分列出；同一值不代表适用于其他工程。单独核对 C1 与头内 USER CODE 的正序与反序，不能把两个 CRC 的顺序直接套到用户码。
- 原生声明**移除**开头两块全一和同步标志（42 字节）、四项未证实设置及其校验（48 字节）。不复制任何厂家外围。自有文件头写明确的实验标识；C1 用 ASCII `XUMI` 的四字节，另换一个非对称值。不假设厂商自动生成这一数值。二进制区预期 1,273 块共 629,247 字节；外部长度为大端位数，共 2,546 字节。保留原 624,470 字节的 EC 和主帧区，不省略零帧。无 ED 内容；尾部四个空块只取这一组实测几何，不能推作所有器件或所有工程的硬核数。
- 同一 [Actions 构建 `d1bfd340`](https://github.com/DreamZora/xumi/actions/runs/53278589939) 直接读描述和源码；编制与生产都不挂载旧镜像。对七稿按[原联合条件](../joint.md)核对接线、单元、主帧和关键字段差分。校验从实发字节独立算出，不用原生布局作协议预期。相对首稿，主帧负载变化必须精确等于 TD 变化集合，计数为 0、2、49、51、51、2、0。逐帧局部校验的异或差分也须相同。若七稿 TD 的固定命令和尾部一致，校验覆盖长度在第一个变化字节后相同，则两类整文件校验各自相对首稿的异或差分也应相同；这不能用来证明绝对值相同。
- 错封装 ID、错主帧宽、漏首帧 EC 续算、移动边界、破坏尾块、截断、两项文件头校验互换或单项错误、用户码文本与命令不一致，都应在协议层定位。改 ID 和宽度须保留有效命令和头部校验。完整传输正确但取了另一稿的主帧必须在对照中拒绝；恢复后再次核实。用原生 `device inspect` 另查有效和破损镜像。保留[上游传输缺项与未消费声明](../../../../docs/studies/pir-regressions.md)的故障边界。

原始资料、校准数据、包、二进制与完整诊断保存在本机私有目录。只挂载所需输入；不启动 TD，不操作板卡，不从未解释的字段补写配置。

### 用户码不是常量

TD 七份控制的文件头 USER CODE 除首尾外均不同。保留“固定命令相同才直接比较两份校验差分”的判据；C1 不同的稿不能记作原始校验差相同。另以明确的 C1 差分补做位置核对：若只有 C1 和主帧区不同，取原厂两份完整 C1 块的异或（含局部校验），按各自范围在后面补到二进制区末尾的零，将它和等长全零各自按已知 CRC-32/MPEG-2 计算后异或。预期此差与原生两稿头部校验差的异或，等于对应 TD 的头部校验差。只计算变化量，不修改、移用或写回 TD 字节，也不从校验求数据。若还有其他变化，逐项列出，不把它混入 C1 差。

另查 36 份原环境的公开参数报告与[40 份焊盘组合对照](../../tdpads/README.md)，区分控制选择、驱动设置对命令的影响。原交付、各组改稿和专门改变生成选项的对照不得互相代替。

## 只改同一份 PNL 的两个公开生成选项

2027-01-02 UTC · 基线 `6da7e87c`。前述协议读取只比较旧文件，另在获准的 TD 环境中作两项独立对照。沿用相同原料、[标准离线重载](../../tdroutes/reencode.py)与 CPU 3，不启动下载器；先查普通 `bitgen -help` 和 `report_param -detail`。固定原灯未编辑稿的 PNL 与 ADC，唯一变量为 `version` 或 `unused_io_status`，两者不同时改。保留原始参数报告列出的 `0x00` 与 `pullup`，验证同一个无编辑工程可以恢复原来全部主帧和有校验的命令，才比较差异。观察结果只归因于本次参数动作，不将隐含默认值写入生产端。

- 版号：先用未指定值、显式 0x00、八处单一位和 0xA5、0x3C、0xFF、恢复。要求工具接受、前后属性和布线不变，重载后明确可查实际值。检验版号是否只替换 C1 高字节，低 24 位、其他命令与主帧均不变。头部 USER CODE 以高位在前对照，另留反序偏差。
- 未用脚：按工具公开选项检查保持上拉、取消上拉以及支持的其他状态，恢复上拉。明确拒绝、不认识、警告或静默保留原值不得记为“更改成功且无差异”。记录命令区哪些寄存器变化、主帧受影响的帧数和位数，与原稿同样核验局部与全文件校验。不得从总位差反推未用引脚配置。若实际入口不支持某选项，保留原结果并从已支持项继续。
- 负例：用正确的传输检查错误的用户码预期；用改变的主帧作未变预期，或若主帧未变则用实际差异区检查。验证完整恢复。重新读回不能替代新 DRC、电气、时序与硬件验证。

## 离线复跑原生片段

从仓库根运行，Python 3.11+、bubblewrap、taskset，绝对路径。KIT 是上述 Actions 的 `pir-linux-x86_64`。MODEL、PREVIOUS、VENDOR 分别是[联合对照](../joint.md#在隔离环境复跑)的 `data/model/expanded`、`native` 和 `loaded`。HISTORY 为[原始对照](../../td/README.md)的 `20270101-066b90fb`，PADS 为[焊盘组](../../tdpads/README.md)的 `joint`。NEW 是私有空目录。挂载范围逐次收窄到该步所需文件，不接硬件。

```bash
tool=(taskset -c 3 python3 -B -m experiments.stage197.tdcarry.transport)
"${tool[@]}" --out "$NEW/produced" produce --kit "$KIT" --model "$MODEL"
"${tool[@]}" --out "$NEW/checked" audit --production "$NEW/produced" \
    --previous "$PREVIOUS" --vendor "$VENDOR" --history "$HISTORY" --pads "$PADS"
"${tool[@]}" --out "$NEW/inspected" inspect --kit "$KIT" --production "$NEW/produced" \
    --audit "$NEW/checked"
```

[准备步骤](prepare.py)只在原始器件描述上替换一段[手写协议](recipe.toml)。Xumi 编制时只挂载该声明，交付时只给一个编制包、源码、引脚和本次参数。生成不依赖 TD、Python、任何旧镜像或其他工程。[独立读回](audit.py)先验证原生片段，再比较原联合对照和厂商传输；最后的原生 `inspect` 仅凭编制包、待检文件复查。看 `checked/report.json` 及 `inspected/inspect.json`。故障副本仅对应无法装载的原生片段，保存在独立私有目录中。

## 限已获许可的 TD 生成参数复核

以下命令仅在 TD 获准隔离的主机执行，不属于上面协议片段的生产依赖。另备一份私有空目录 NEW；INPUTS 是[七稿用户对照](../joint.md)的 `plans/inputs`，TD 与 LICENSE_DIR 是已获许可的本机安装目录与许可目录，LOCK 为同机共用的 `.td-session.lock`。每个选项单开工作目录，只在原来的 `base.pnl`、`base.adc` 上执行批处理，不连接设备。

```bash
for group in help version pads; do
    flock -x "$LOCK" taskset -c 3 python3 -B -m experiments.stage197.tdcarry.transport.options \
        "$group" --td-root "$TD" --license-dir "$LICENSE_DIR" --inputs "$INPUTS" --out "$NEW/$group"
done
```

CPU 亲和性只含核 3，且设置 `flow thread 1`；这不保证 TD 的 bitgen 只建立一个软件线程。不同稿中的错误须看 `sample.json`、`td.log`、实际选项回执和是否生成完整结果，不把退出码为 0 单独当作确认。

### 版号的独立原生对照

在 `dc07ec23` 的初读中，版号只改变 C1 高字节；未用脚选项还改变了主帧。按上面的原判据先完整核对 TD 每一稿，不能因退出成功就认定新值已生效。原生对照沿用 12 个不同的版号参数，低三字节一律自选 ASCII `UMI`，不读取 TD 输出。逐稿相对显式 0 检查：

1. Xumi 的硬件、主帧和其他块应不动；C1 整块含局部校验的异或差必须逐字节等于 TD 对应的版号变化。
2. 两项整文件校验分别从各自的后缀长度独立预测。Xumi 省去的 CA、C4 在 C1 之后，两类后缀相比 TD 应分别缩短 20、24 字节；不能直接套用 TD 的校验差。以错误的后缀长度和错误版号作负例。
3. 单查未用脚改动是否触及原 2,927 位窗口，不把窗口外的变化当作可写的物理字段。原实验片段和板级隔离规则保持不变。

```bash
"${tool[@]}" --out "$NEW/versions-native" produce --version-series --kit "$KIT" --model "$MODEL"
taskset -c 3 python3 -B -m experiments.stage197.tdcarry.transport.properties \
    --out "$NEW/matched" --original "$VENDOR/base" --native "$NEW/versions-native" \
    --version "$NEW/version" --pads "$NEW/pads"
```

第一步不装载厂家任何输出。第二步才在断网环境合读各方的实际交付，检查选项与工具回执、完整 PNL 正文、两项文件校验和每帧。输出摘要见 `matched/report.json`；任何缺件、选项没有生效或回执不符都报错。

## 未用脚与完整分频器相差的 91 位

2027-01-02 UTC · 起点 `d48a236b3`。上述 126 个位置是**变化集合**，并不保证默认 `pullup` 时各位都为 1。以连接完整的分频器 `connected-7` 七稿为主，`connected-6` 为旧版参照。核对各稿交付的 1,259 帧，单列遗漏的 1、误写的 1、与三个选项变化位置的交集。先查现有窗口有无重叠，不能用未用脚名称解释所有外围位。沿用[焊盘组风险](../../tdpads/README.md)：引脚与电气选项会关联变化，不能把同一份交付的未知字段当常量抄进器件包。

- 若默认项能解释遗漏，再对相同接脚但逻辑不同、以及另一组接脚的自有工程分别只改未用脚策略。每组要求实际参数回执和读回 PNL 正文不变（生成选项除外），比较全部帧；若新工程多占用一个脚，预期该脚对应的两处策略变化消失，不能继续给该脚施加未用脚配置。不能据总体数量猜具体归属。按实际可用的同脚与换脚输入逐项核实。
- 分开校准与独立核验。只用对照设计的有明确选项差分的字段建立已知脚集的规则，不拿待验分频器镜像做训练模板；逐位核对原灯、改变设置、撤回及七稿。引入漏位、反相、错误设置或使用已占用脚等反例。若只确认一组位置的共同语义，就明确约束到该组，不把它推为任意封装脚。板级电气、启动命令、未分解的位另计。

**初读与新的对照。** 初读发现 126 个位置在默认上拉时全为 0，不能直接解释任何一个缺失的 1。仍需把可证的 0 与原生观察包未覆盖而为 0 区分开。以[同批可原样重载的手写灯和串口](../../tdclock/systems.md)单独执行五稿 `pullup → none → pulldown → keeper → pullup`。手写灯与分频器同脚；串口仍占用 P34、P50，不占 P23，新增 P54、P52。只用手写灯前三种独立控制（上拉、无拉、保持）预测原分频器的四种设置；用下拉和恢复检查逻辑，不能用二者改模型。

若是每个未用脚各两位，手写灯的 126 位应与分频器同位。换串口后预测减少四处、另增两处；增加的两处中，至少一处必须同时命中[之前单改 P23 上拉](../../tdpads/README.md)独立确定的位置，并查明该位是否属于遗漏。不能以 P52、P54 同时改变来区分它们各自的地址。真实输出还须检查版号、其他寄存器、尾部、局部与全文件校验，换脚组与同脚组分别判定。

**原生声明。** 用 [Actions 53313691404](https://github.com/DreamZora/xumi/actions/runs/53313691404) 的 `b8f04b7f`，按该提交三脚分频器的源文件和 `connected-7` 制包输入执行。沿用完全相同的 23 位电路、已占三脚和布局布线，核对默认七稿及保持原设计时另三种未用脚策略。只发出测量区，不涉及任何启动命令。已占引脚作为固定的试验条件逐项核对；[配置组](../../../../docs/stage-191.md#只有配置位没有可放置站点)是任一触发，不能假设它能检查三脚同时占用。单一资源仅表示 126 个共同受控的位置，不能把它们逐个归入未用脚。另以相反写值排除省略显式 0 的实现。

### 在获准的同机环境复跑未用脚试验

沿用上面的 `TD`、`LICENSE_DIR`、`LOCK` 和 `NEW/pads`。A 是私有 through197 归档，固定使用 `eg4-53313691404` 的程序、`tdcarry/connected-{6,7}`、`tdcarry/join-td-1`、`tdroutes/clk-full-id-2`、`tdpads/single` 和初始脚本 `tdcarry/transport-cmd-version-1/original/flow.tcl`。这些原件缺一不可。OUT 为 `$A/tdcarry` 下新的 `transport-*` 目录。

```sh
for name in hand_blink yadan_monitor; do
    flock -x "$LOCK" taskset -c 3 python3 -B -m experiments.stage197.tdcarry.transport.options \
        pads --design "$name" --td-root "$TD" --license-dir "$LICENSE_DIR" \
        --inputs "$A/tdroutes/clk-full-again-1/second" --out "$NEW/$name"
done
flock -x "$LOCK" taskset -c 3 python3 -B -m experiments.stage197.tdcarry.transport.unused \
    --archive "$A" --hand "$NEW/hand_blink" --serial "$NEW/yadan_monitor" \
    --divider "$NEW/pads" --out "$OUT"
```

[训练进程](unused_check.py)不挂载分频器、串口的 TD 镜像或手写灯下拉、恢复两稿。原生编制只挂一份描述，生成只读一个编制包、锁定的源码和对应引脚。另在读回进程核对所有原件。核查 `train.json` 和 `audit.json`；`fields.json`、实例描述和镜像限私有归档使用。
