# EG4S20NG88：固定接线，核对三只焊盘的控制

2027-01-02 UTC · 起点 `fc6c9786` · [已有灯的两份同沿状态](../../../docs/stage-194-eg4-registers.md) · [三处接脚的原件](../tdclock/systems.md)。只在离线授权环境使用 TD 2026.2_SP1 用户态 `read_pnl`、`read_adc`、`write_pnl`、`bitgen`。始终用原灯 P34、P50、P23 和原接线，不改变引脚电压，不连接实物。控制故障样本不能上板。

[上游风险](../../../docs/studies/pir-regressions.md)：[Yosys 的 Eagle 黑盒](https://github.com/YosysHQ/yosys/blob/890d930490ade901aa9cd5f9406ac8a476d7964f/techlibs/anlogic/eagle_bb.v)只能确认接口，不能用默认值补原件。[X-Ray 的补写逻辑](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/utils/fasm2frames.py#L171-L250)表明同一电气标准可能涉及周边资源；只对实测同址组合下结论，不假定本器件也按组传播。禁止将未发生变化、未回读或未被消费的声明误记为成功。

- 校准：P23 单改输出时钟沿、CE 极性、SR 极性、SR 同异步、复位值；另试输出驱动 4、12、快沿、上拉，及 P34、P50 各自去上拉、开启迟滞。与原稿和撤回共十五份。各次单独核对 PNL 属性、端点与整张接线、全部 1,259 个主帧、两种文件校验。任何异常、无位差或额外属性变化单列。若 ADC 覆盖电气属性，另验显式 ADC。先判定同组是否可组合，重叠不得简单异或，不同驱动强度互斥。
- 生产：不提供原图或 TD 镜像给 Xumi。`10315696` 使用 schema 2，仅保留实测可区分的控制选项。目标是同一份包中的输出触发器从 Xumi 域、使能方程、复位值选模式，逐份与 TD 单改和实际组合比较。若单改字段不相交且可区分，组合预期为所选单改的并集，绝对值须同时包括零与一；电气选项作为明确数据限制，不在逻辑中造假。外部 D、CE 和内部复位仅作为观测边界，不引入厂家的外围。
- 组合：至少检查反相时钟与使能、同步置位、反向复位与使能、全部已校准控制合用、跨引脚联合改变和恢复。每项比较主帧变化的确切位置，并对原生镜像独立还原配置及行为；用相反有效沿、保持、复位优先、停钟断言、错脚、损坏校验和合法校验下的错误配置做反例。恢复后重读。依赖未公开的电气行为、真实延迟、未测选项及上电状态不计通过，模糊或缺失时不得推断。

## 采集单改

STABLE 是[原灯无改动重载](../tdclock/systems.md)的 `yadan_blink/td`，ADC 是[同一原稿](../td/README.md)默认种子 1 的 `inputs/top.adc`。为三只焊盘保留各自的方向、引脚、网及 LVCMOS33。只修改用户 PNL。需要 Linux、Python 3.11+、bubblewrap、已获准的本机 TD 及独立私有输出根 PRIVATE；从仓库根运行，所有目录参数给绝对路径：

```bash
set -eu
umask 077
pads=(taskset -c 3 python3 -B -m experiments.stage197.tdpads --stable "$STABLE")
encode=(taskset -c 3 python3 -B -m experiments.stage197.tdroutes.reencode --mode encode
        --td-root "$TD_ROOT" --license-dir "$TD_LICENSE_DIR")
"${pads[@]}" request --adc "$ADC" --out "$PRIVATE/inputs"
"${encode[@]}" --inputs "$PRIVATE/inputs/samples" --out "$PRIVATE/single"
"${pads[@]}" train --single "$PRIVATE/single" --out "$PRIVATE/training"
```

只看 `training/report.json` 的各改单项变位数和重叠；`training/model/fields.json` 是本机观察数据，禁止公开。任何 `changed attribute or connection` 都要先看 `td/check.pnl`，不能把请求的设置当作读取结果。

## 交叉验证

- 保持 P23 输出数据端、CE、复位与时钟端点原样。单独输出寄存器实验将 D、CE、复位作为可驱动观察点。对可区分的二态属性，用一个编制包约束同一只触发器的物理模式，受测设计的实际采样沿、复位类型和极性、使能极性、复位值决定选择。除校准样本外按上述顺序留组合，不得从组合稿补码。
- 同一程序还要对[分频灯](../tdcarry/README.md#原生投影与独立检查)输出完整的 936 位旧窗口与新增可证实位。保持原来输出寄存器的采样、复位、使能和数据，另做驱动、上下拉、迟滞等电气属性变化。除这些字段外，原生主帧负载还应与旧观察包相同。电气约束只从显式包选项决定，不根据布线猜测模拟行为。仅变更这些设置的 TD 比较要保留相同的整机接线。

## 单改结果与组合预期

[`ae5e514f` 的十五份控制](evidence/ae5e514f/report.json)全部保持其余属性及接线。P23 五项寄存控制各一位；输出驱动从 8 改 4、12 各改变 4、3 位，两者重叠两位，取两组并集的五个位置核对三码，不提供叠加两种驱动的选项。P23 的快沿、上拉各一位。P34 与 P50 则各有关闭上拉一位、开启迟滞两位。三处累计 18 个不同地址。只有驱动强度的两个互斥选项共享地址。

- 独立交付 P23 的 32 种组合并撤回，按单改地址重放全部五位、保持及同步与异步复位。输入改变期间第一有效沿强制复位，之后分别验相反沿、禁止写入、停钟复位和复位与写使能同拍。实测字段与数字模式的对应只能证明本组接线下的映射，不证明芯片电气行为。
- 在原分频工程上，依次比较默认、P23 驱动 4 + 快沿 + 上拉、两输入同时无上拉且有迟滞、驱动 12 + 快沿 + 按键输入迟滞、驱动 4 + 快沿 + 输出上拉 + 两输入同时无上拉与有迟滞、撤回。预期变化位数为 0、6、6、6、12、0，须逐位核对全部 954 个字段。再加一稿同址控制与电气组合，五项控制全改，电气选最后一种，预期 17 位。

在生成组合参考稿前先执行 Xumi。KIT 为 [Actions 53271304150](https://github.com/DreamZora/xumi/actions/runs/53271304150) 的 `pir-linux-x86_64`，DIVIDER 是[前述原生生成](../tdcarry/README.md#原生投影与独立检查)的 `trained/model/divider`。控制稿的三个内部输入不是新增封装脚；混合稿 P50 仅用于观察输入设置，复位仍从内部端点观察。

```bash
taskset -c 3 python3 -B -m experiments.stage197.tdpads.generate --training "$PRIVATE/training" \
    --divider "$DIVIDER" --kit "$KIT" --out "$PRIVATE/production"
"${pads[@]}" combinations --adc "$ADC" --out "$PRIVATE/references"
"${encode[@]}" --inputs "$PRIVATE/references/samples" --out "$PRIVATE/joint"
```

PRIOR 指向原 936 位原生结果 `produced`，只在核对时挂载：

```bash
taskset -c 3 python3 -B -m experiments.stage197.tdpads.compare --stable "$STABLE" \
    --training "$PRIVATE/training" --prior "$PRIOR" --production "$PRIVATE/production" \
    --joint "$PRIVATE/joint" --out "$PRIVATE/checked"
```

`checked/report.json` 分开记录每次绝对位值、完整主帧变化与已核验事件。`production/model/control` 是独立寄存器的原包，`production/model/default` 是在灯工程默认设置下叠加三只焊盘已核实字段的描述。两者均使用 `pins.json`。先查受测程序及实际网表，再看每个故障与撤回。样本主机不加载任何额外编译器；不要公开私有器件描述、原程序输入和传输。
