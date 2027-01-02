# 从一个 MSLICE 扩展到同一逻辑块的其余表

2027-01-02 UTC · 起点 `284f3d3e` · [原先的单表外推](../tddata/sites.md) · [上游反例](../../../docs/studies/pir-regressions.md) · [固定程序](https://github.com/DreamZora/xumi/actions/runs/53215857912)

## 预登记：名字中的 F 和 G 不能替代实际输出

[UG301 v1.5](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/技术文档/EG4/使用指南/8fh487dsjhwre78gion3q4/UG301_EAGLE%20Series%20FPGA%20Libraries%20Guide%20for%20HDL%20Designs.pdf) 第 19、20 章和本机同版手册：逻辑模式下每片 M 含两张四输入表，L 有两组 F、G 输入表。只观察四输入 `a,b,c,d`，地址低位在前。第 i 组 M 和 L 的 F 经 `f[i]`，L 的 G 经 `fx[i]`；L 用 D 和 C 直通，排除 E、MI、FUNC5/6/7 和进位。此次不假设它们能同时使用，也不沿用某张表的脚距或相邻行交换。

1. TD 2026.2_SP1，EG4S20NG88、NA，种子 1、单线程。分别固定一张表，原有 P2～P5 输入和 P10 输出。每份只用一片 M 或 L、无寄存器，物理约束 z0、1 为 M，z2、3 为 L。核对选中脚和另一组接零、表的逻辑属性、物理站点、门级与布线网表，以及实际 PNL 有序连线和 SDF。若工具拒绝直接输出该脚或隐式更换模式，不把位变化当作已验证逻辑。
2. 训练位置 x1y56，每片 M 只测 F1，两片 L 各测 F0、G0、F1、G1。逐一给出 `0962` 与[五次行标签](../tddata/README.md#在同一位置区分-16-行-lut-内容)，独立按 `row+1` 的编码核对响应。要求每张表 16 个不同的行位，极性可确定；训练中的端点、位置、其他模式及有序连线全部相同。十张表不得互相覆盖，亦不得与[原两张 M 的 F0](../tddata/sites.md)重叠。缺项不补零。
3. 保持每一 z 的逻辑行顺序，**只用既有 M.F0 的平移**预测同一位置其他表。沿用原先跨列组与时钟脊的修订；用同一 z0 参照，不把 z1 的交换顺序移给其他表。训练时未用的 x3y54 和 x38y4 区域分别靠近和越过时钟脊。先从纯声明向同一个 Actions 程序供给这两处的十张表各 `0962`、`F69D` 和 `A6C5`，再采集相应 TD 的已布线数据。独立检查每份每行取值，反相改 16 位，非对称表变化由逻辑异或计算。按[真实换脚反例](../../../docs/stage-194-eg4-pins.md)，**不同位置之间不直接比较负载差**，同址各次实际接线和延迟需相同；每个同址改稿的完整 1,259 帧负载差必须相同。镜像只含表的观察字段，不能下载。
4. 错稿：交换地址 0、1，漏一位，颠倒极性，借用相邻表，错用 F 输出代替 G，篡改主帧校验，均要分别拒绝。恢复真实输入后逐址通过。核查模式、接线和实际传输，防止[同脚换模式](../../../docs/stage-187-fracture.md)及[错误归因于可达路径](../../../docs/stage-194-eg4-graph.md)。不将命令返回成功、位数统计或空白外围当行为验收。

## 在原隔离环境复跑

先按 [TD 对照](../tddata/README.md#离线复跑)准备 TD_ROOT、TD_LICENSE_DIR、KIT 和原封装报告。以下用 `$ORIGINAL` 表示原单表目录（含 resources、planes），`$TRAINING` 表示[跨站点对照](../tddata/sites.md)的五对训练稿目录，`$PREDICTIONS` 表示修订 `284f3d3e` 生成的私有预测目录。用不在源码内的新目录 PRIVATE。从仓库根执行；只在授权的离线对照主机使用。原始日志与地址不得上传。

```bash
set -eu
umask 077
mkdir "$PRIVATE"
collect() {
    taskset -c 3 python3 -B -m experiments.stage197.tdhalves \
        --td-root "$TD_ROOT" --license-dir "$TD_LICENSE_DIR" --group "$1" --out "$PRIVATE/$1"
}
collect first
collect labels
taskset -c 3 python3 -B -m experiments.stage197.tdhalves.compare train \
    --kit "$KIT" --first "$PRIVATE/first" --labels "$PRIVATE/labels" \
    --planes "$ORIGINAL/planes" --package "$ORIGINAL/resources/inventory" \
    --m1 "$TRAINING/x1y56z1" --predictions "$PREDICTIONS" --out "$PRIVATE/prepared"
collect test
taskset -c 3 python3 -B -m experiments.stage197.tdhalves.compare verify \
    --test "$PRIVATE/test" --prepared "$PRIVATE/prepared" --out "$PRIVATE/verification"
```

`prepared/fields.json` 仅包含原位置的十张表，键如 `z2_G1`，每项按逻辑行列出主帧有效负载内的 16 个位址，从首帧首字节高位起算。`model/shift.json` 是两个目标相对于该处的位移。校准进程只读取原位置的标签及先前 M.F0 的观察，不读待测位置上其他表的 TD 稿。生产进程没有原工程、TD 或厂商镜像。最后核对 `verification/report.json` 的 20 组输出和六个错稿。程序、覆盖与限制见[结果](../../../docs/stage-194-eg4-halves.md)。

## 五输入时，哪半张表对应 E=0？

`8872d849` 已验证固定四输入的十个物理表位序。下一题只验同一路 F、G 组成的 `FUNC5`，不将观察到的配置位视作模式切换位。[UG301 §19 的示例](../tdtruth/README.md#预登记)将 `e` 接第五输入，但没有提供哪半表对应 E=0 的布尔方程。先对五输入的独立行为 RTL 分别生成 `A6C50962` 和 `0962A6C5`；P2～5、P11 分别是 a～e，P10 输出。若映射为一片 L、无寄存器，且能从门级及布线网表追到每个脚与选择器，就按实际脚序分别检验 F 靠低和 G 靠低两种假设，必须有且只有一种在 32 行上全部满足。若分解成其他逻辑，记录结果，不用名字推断选择极性。不同输入顺序分别计算，不能默认同名信号仍接同名脚。

新核对组固定 x3y54 的两片 L、各高低两组，共四处。已校准的十张表和原 M.F0 位移不变。先从同一个 Xumi 模块生成 `A6C50962`、`A6C50D62`、`62D90D62`，再由 TD 物理例化显式双半表。分别只改低半一行、第 10 行；或只改高半，再恢复原稿。要求同址其余属性、PNL 有序路径和 SDF 不变，输出确实经过 `LSFMUX=FUNC5`；读取全部 32 行和完整主帧差异，低半变化不能翻动高半。强制颠倒半表、单改 E 固定值、交换两组、有效校验但多翻无关位均须拒绝，恢复后通过。保留首轮工具漏映射或错误假设。与原题相同，只核本机授权数据。

### 独立 RTL 的初次定位

`01f2be11` 的两份 [RTL](logic5.v) 均生成一个 AL_MAP_LUT5，布线后均为 L 的第 0 组 `LSFMUX0=FUNC5`。A 至 E 脚与原序相同。检查器应从实际 `INIT` 和 `INIT_LUTF0/G0` 分别恢复；假设 E=0 选 F、E=1 选 G，独立 32 行的输出需全部一致。保留颠倒半表试验。两稿另将利用已校准的片内地址读取实际主帧。**不利用这两份输入拟合位址。** 后四处显式组合的地址按 F 后接 G 的行序冻结；E 必须来自 P11，另四脚和 P10 不动。增加两半表均有改动后的撤回，核对恢复后的完整主帧负载。

### 用既有字段复核五输入组合

沿用前节的目录和 `collect`。ORIGIN 为[单表五稿](../tdtruth/README.md)含 first、inverse 的目录，用它与五对训练样本的下一行求原步长，恢复行为 RTL 经 TD 自行选择的位置。该步骤发生于核对侧。

```bash
collect logic5
taskset -c 3 python3 -B -m experiments.stage197.tdhalves.five project \
    --kit "$KIT" --prepared "$PRIVATE/prepared" --out "$PRIVATE/project5"
collect func5
taskset -c 3 python3 -B -m experiments.stage197.tdhalves.five verify \
    --logic "$PRIVATE/logic5" --func "$PRIVATE/func5" --native "$PRIVATE/project5/native" \
    --prepared "$PRIVATE/prepared" --origin "$ORIGIN" --down "$TRAINING/x1y55z0" \
    --out "$PRIVATE/verification5"
```

[实际变化](evidence/c0c1d7c1/report.json)以相邻两稿为准，按 F、G 分列。缺失路径仍须报告为未知。

## 六输入和七输入：隐式级联究竟发生在哪组

起点 `80757eda`。UG301 v1.5 第 42 页显示六输入时两组五输入接相同 A～E，`mi[0]` 另取一位，两组 `LSFMUX=FUNC5`、`LSFXMUX0=FUNC6`，使用 `fx[0]`。第 40 页另列 `LSFXMUX1=FUNC7`；[公开结构资料](../../../docs/studies/fabric-eg4-yadan.md#让真实物理结构决定选择)称两片 L 可合成 LUT7，但没有给出选择极性和隐式接线。不能从命名推断级联角色。[先前的片内冲突](../../../docs/stage-194-eg4-public.md)只说明占用关系。

1. 先取不对称的六输入表 `62D983B2A6C50962` 和七输入表 `C2713F65F0A7DC1062D983B2A6C50962`，另将各自上下半表对调。按 A 至 G 从低到高顺序，分别用行为 RTL 表达，输入 P2～5、P11～13，输出 P10。TD 沿用前述设置。逐个门级与布线后脚核实，分别观察是否映射成一片或两片 L，记录实际 F/G 的 LUT4 字段、选择脚和末级输出。按实际逻辑接线穷举选择极性，不能把单一用例反推的表序直接当完整行为。若 TD 另行分解，不按预设级联计入。已知公共资料未说明的选择器输出必须有独立依据。
2. 若行为路径有唯一对应，原先四输入的物理行位置在六、七输入上复用，不能重做位址校准。**先交付原生结果，后生成独立对照**：在保留位置 x3y54 由已确定的接脚与模式显式组合（是否受支持先用初稿确认），六输入两片 L 各测一路，七输入两片合用。仅在允许的模式用固定输出，不通过更换工具隐式路由掩盖失败。预登记真值改动：逐次翻转逻辑行 0、31、32、63，再对七输入翻转 64 和 127，最后撤回。每次都只相对原稿翻一行，要求其他逻辑属性和整条路线不变，每稿对应的 1,259 个主帧负载差异仅一位，末次回原值。检查全部行，错位、半表/片间调换、单翻边界位、CRC 错误和恢复。
3. 生产使用同一 Actions 程序，不使用 TD 外围。若物理原语级联不可独立指定，记录具体错误及适用条件；不能用无法核实的暗线或缺失 SDF 得出真实可达性。程序、试验及保护同前。

### 保留首个负例：七输入没有走 FUNC7

`63b88cdf` 两份行为六输入稿实际各用了两张 LUT5 和一张 LUT3，先反相半表再由末级选择并恢复极性。七输入各用两张 LUT6 和一张 LUT3；两片真实 L 选择 `LSFXMUX0=FUNC6`、MI[0] 接第六位，末级为一片 M。没有 `FUNC7`，故不以这四份实现证明隐式级联。[DS300 结构图](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/技术文档/EG4/数据手册/DS300_Eagle_Datasheet.pdf#page=12)中的片间 LUT6 I/O 不能由这份外部选择器推断其方向和开关。原两种行为网表按实际端口和最终主帧内容逐行复查，尤其看六输入两半反相和七输入显式选择的不同。

下一步固定同一逻辑块 x3y54：六输入分别放 z2、3，低 32 行取组 0，高 32 行取组 1，均从 `fx[0]` 出。七输入明确采用两片 L 加一片 M，在 z0 的 F0 用一张四输入表实现 2:1 选择，第四脚闲置，两半行重复；绝不当作 FUNC7。这组的高低位置按实际 Xumi 生成的接线事先冻结，检查全部 128 行，必须与相同位置、相同极性的 TD 自有例化镜像的表位变化一致。高低两路可交换位置，但不能改变选择器和内容的对应。若一次合成没有得到应有的组合边界，另列该局限。每个宽度沿用上述逐次变更，三组分别核对 6、6、8 份。

`594ddb36` 已生成 20 份原生宽表交付。七输入实际为前六输入共享、组 z2 在低半，z3 在高半，单路 M 分别接 g、低半结果、高半结果，第四输入未使用。观察到末级真值 `E4E4`，与手算 `g ? 高半 : 低半` 在两个未用地址值上均一致。TD 确认组将按这个固定次序例化。前四份普通 RTL 的真实映射另查逐个实际输入、末级选择及位表，不能用这一份位置说明它们也用了相同的布局。

### 复查宽表

沿用[四输入环境](#在原隔离环境复跑)和[五输入使用的 ORIGIN](#用既有字段复核五输入组合)。以下按原次序采集独立行为对照、生成原生结果、采集物理对照，再复查。

```bash
wide() {
    taskset -c 3 python3 -B -m experiments.stage197.tdhalves.wide \
        --td-root "$TD_ROOT" --license-dir "$TD_LICENSE_DIR" --group "$1" --out "$PRIVATE/$1"
}
wide behavior
taskset -c 3 python3 -B -m experiments.stage197.tdhalves.wide_project \
    --kit "$KIT" --prepared "$PRIVATE/prepared" --predictions "$PREDICTIONS" --out "$PRIVATE/wide"
wide physical
taskset -c 3 python3 -B -m experiments.stage197.tdhalves.wide_check \
    --prepared "$PRIVATE/prepared" --predictions "$PREDICTIONS" --training "$TRAINING" \
    --origin "$ORIGIN" --behavior "$PRIVATE/behavior" --physical "$PRIVATE/physical" \
    --native "$PRIVATE/wide/native" --out "$PRIVATE/wide-check"
```

[逐稿判据](evidence/8b933519/report.json)以同组 first 为基准。宽表字段之外不得有任何其他负载变化。所有物理位置只在受控环境读写。

### FUNC7 可否通过手册中的模式选择真实连通？

`21a2b9d4` 已见四份普通行为 RTL 都不选 FUNC7。进一步检查是工具不能识别手册名，还是承认该值但不保留远端依赖。内附 `arch/eagle_macro.v` 的明文宏注释在 LSFXMUX1 旁列出 FUNC6，UG301 §19.3 却列 FUNC7；不依据注释或用户字符串通过综合推断支持。

保留 `wide.v` 中两片 L 及 128 行初值，去掉末级 M。在其中一片让 MI[1] 接第七位，`LSFXMUX1` 明确取 FUNC7 并从 `fx[1]` 直出，另一片用单独的 P14 引出 `fx[0]`，避免无用输出被删除；两片互换角色复查，再换回明确的可用控制模式。保持其余材料不变。若拒绝，分别定位命令、首条错误、警告和终止状态；若接受，则逐稿查真实位置、工作模式、出口、对端保留、连接和 SDF。检查是否有证据能说明另一半的实际传播。没有完整数字模型、实际源端到输出的组合依据和物理控制字段时，仍不能将两片判为已验证的 LUT7，不推断级联可用。

`6053a3f7` 的两次 FUNC7 和两次 FUNC6 直出均正常退出，PNL 和物理属性均保留目标。前两份 SDF 比后两份少 12 条 INTERCONNECT 和 11 条 IOPATH。改变输出脚本身也会改变路由，不能据此认定 FUNC7 引起时延漏项。追加同脚对照：`fx[1]` 和其他接线不动，只把 LSFXMUX1 从 FUNC7 改成手册给出的 LUTG，再恢复 FUNC7；检查所有有序路线、属性、主帧位差和时延，区分功能选择变化、端口相关漏项和另行改道。若只改参数且实际连接不变，预期其他表内容相同，主帧至少存在一个不同位。结果仍不能证明远端来源、选择极性或默认状态。

`6643eaa9` 两片实际观测到 FUNC7 与 LUTG 之间恰好一位不同，两个角色的 PNL 排除头部时间和该字段后完全一致，SDF 排除日期后也相同。再验证两个同时存在的假说：该位是仅限当前条件的局部关联位，且与相应 L 的 LUT4 行有同样的位移。使用在另一列组、两条时钟脊之外的 x38y4，先按先前确定的相对位移预测，再收一套相同八稿。正确时要求随移动保持同一对应、极性、地址不落在已核十二张表内、恢复不改任何负载。另查两位置两角色中用 FX0 替换 FX1 时关联或路由是否相同。错取另一片、把换脚差分当作模式位、同脚撤回未清除均须拒绝。该关联即使通过也不是级联逻辑或实际传播的证据。

### 复查固定出口和模式差分

用 `cascade` 采集第一处，调用 `cascade_check` 生成受控的位置预测。再指定 `--remote` 采集第二处，`--proposal` 仅传入先前的受控预测。报告只公布数量，不导出地址和厂商材料。

```bash
td=(--td-root "$TD_ROOT" --license-dir "$TD_LICENSE_DIR")
model=(--prepared "$PRIVATE/prepared" --predictions "$PREDICTIONS" --training "$TRAINING")
taskset -c 3 python3 -B -m experiments.stage197.tdhalves.cascade \
    "${td[@]}" --out "$PRIVATE/near"
taskset -c 3 python3 -B -m experiments.stage197.tdhalves.cascade_check \
    "${model[@]}" --samples "$PRIVATE/near" --out "$PRIVATE/prediction"
taskset -c 3 python3 -B -m experiments.stage197.tdhalves.cascade \
    "${td[@]}" --remote --out "$PRIVATE/far"
taskset -c 3 python3 -B -m experiments.stage197.tdhalves.cascade_check \
    "${model[@]}" --proposal "$PRIVATE/prediction" --samples "$PRIVATE/far" --out "$PRIVATE/checked"
```

注意 `remote_dependency=not_verified`：TD 保留属性与位差，不提供从远侧半表到汇合点的独立数字行为证据。
