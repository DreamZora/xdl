# 最低位反相表必须有真实输入

2027-01-02 UTC · 基线 `310d2fcd` · [第一段进位的实际接法](../../../../docs/stage-194-eg4-carry.md) · [2,927 位观察窗](../joint.md) · [既有接线](../../tdroutes/divider/README.md)。本轮按同机离线 TD 例外，使用 [Actions 53278589939](https://github.com/DreamZora/xumi/actions/runs/53278589939) 的 `d1bfd340` 原生程序。只使用已有用户工程报告与已冻结的校准；不接触安装内容、受保护模型或硬件。

## 预登记

原始最低计数位 Q 同时驱动首个 L 增量段的进位入口和本片 M 的 D1 脚。原观察包把 16 行最低位反相表放进第一段的固定写位，`adder:3:a:1:out` 只有一个 A0 接收脚。即使所有表行都写对了，也无法由这个单元确认 D1 一路实际接通。该脚在原 88 个普通数据接收端**之外**，本轮另计。按[上游 #76 的直通与功能互占及 VPR 选路身份风险](../../../../docs/studies/pir-regressions.md)，不能双占 M 表、不能靠相同终点证明接线、不能让删一支也通过。

1. 在挂载目标传输之前，从已知物理接脚和独立校准核实 Q 到增量入口两步、到 D1 脚三步。每步必须具有唯一物理前驱、匹配已核对的字段、已知来源且能按实发值区分候选。仅按同网或相对位置相近猜测的来源不算作已核实。若缺项则先报告首个差异，不从目标传输推导写值。
2. 保留所有原位置，原先第一段只保留四张 L 子表和自己的资源。M 的 16 行由独立的反相单元负责，仅用 D1 寻址，D 为最高位，十六行低八位为一、高八位为零。由接收该结果的寄存器负责 F/MI 选择。原生 `count +% 1` 不支持拆开时先保留该失败，再用 `cat(slice(increment,22,1), !bit_at(count,0))` 复验，未用的第一段和位 0 禁止接任何消费者。另提供不含这个空口的数据声明，直接以最低位作首段进位输入，A、Q 各只保留两位；只有实际原生求解成功才能计作支持。
3. 不改变[七稿](../joint.md)的改表、换轨、复位和撤回顺序。对照 Xumi 旧窗口和相应 TD 原件；每次检查原 2,927 处及所有新增选源，确认两支都来自同一根 Q，逐步由实际配置反查导体并核对布局，原 73 个终端路径全部保留。分别从物理接线及交付单元回放全部计数与亮灭状态；全主帧差集依次为 0、2、49、51、51、2、0。恢复原字节。
4. 分别断开两支必要入口、让首段抢占 M、让同一位互相反写、把 F 选择换成 MI、将 D 脚误作其他地址脚、破坏一处选择码后重算校验。应在交付前或独立读回拒绝，并验撤回恢复。缺弧、未核实的 PIP 和整片电气行为另列；不产生可下载厂商镜像。

## 生成两种接线声明

在执行过[七稿联合对照](../joint.md)的许可内主机上，从仓库根运行；以 Linux、Python 3.11+ 和 bubblewrap 为前提。`ARCHIVE` 是原隔离归档目录，准备校准和物理报告的命令在[选源复跑](../../tdroutes/divider/README.md)、[寄存器输入复跑](../selector.md)；目录明细在[隔离入口](__main__.py)。`work` 以下三个输出目录必须尚不存在。生产只读仓库公开源码、Actions 程序、编制包和接脚，不挂载厂家传输。

```bash
work="$ARCHIVE/tdcarry"
helper=(taskset -c 3 python3 -B -m experiments.stage197.tdcarry.helper --archive "$ARCHIVE")
"${helper[@]}" --out "$work/helper-graph" prepare
"${helper[@]}" --out "$work/helper-native" produce --prepared "$work/helper-graph"
```

从 `data/device.toml` 编制显式反相对照。只将[原稿](../divider.xum)中的一条更新改为以下方程，不增加状态：

```xumi
next count = cat(slice(increment, 22, 1), !bit_at(count, 0)) & keep
```

`data/split.toml` 另将首段改成两位，`carry_in` 接原最低位，省掉未用的和位。程序 `d1bfd340` 上，直接用原方程交付这两种数据都应失败。诊断中的预算耗尽不能当作硬件无解的证明；旧模式的输入、输出角色无法表达所需的双支路。

## 按两条依据独立验算

```bash
"${helper[@]}" --out "$work/helper-read" compare --production "$work/helper-native"
```

[读取器](compare.py)从位置和物理接脚还原两支路径，用原 73 端点的校准，另从原双位训练中仅改高位寄存输入的两份传输独立定位选择位。检查反相表的实际 16 行、取数方式与各自写入的站点。按镜像逐段追溯实际前驱，再对照已布单元和网络。两个入口分别检出选择码错误；反相表交换 C、D 脚和改坏一行分别检出。镜像判错后重新读取撤回稿，要求完整原生字节一致。

## 预登记：去掉观察口后直接使用进位输入

承接[显式反相对照](evidence/f52316d0/report.json)与 `0c3d74c2` 固定的三脚原稿及去观察口脚本。去掉顶层 23 个观察口及其空站点，内部导体、原有约束和已校准字段不动。只接 P34、P50、P23；更新方程直接用 `count +% 1` 的结果，不切片、不手工拼接，不允许用未连出的低和位。

- 先用原程序 `d1bfd340` 和 `split.toml` 的三脚变体保留原稿第一处失败。候选只换 Actions 的程序，重新编制同一份器件数据。每稿应交付 57 个单元，只有一个输出脚，首段的 CI 和反相表都接计数位 0 的真实 Q；首段只有两位和及段间进位。两支路的物理终点、占用、选源与上节相同。
- 其余七稿、2,959 位、状态穷举、四个交付反例与五个读回反例不变。逐稿与旧程序显式拆开的交付比较完整原生字节，任何多余的物理变化都须定位。撤回必须恢复首稿原件。

从前述 `helper-graph` 生成一份去观察口的数据；原程序与新程序分别编制，使用相同的 `divider.xum`。此处 `KIT` 指候选 Actions 包，`CANDIDATE` 为对应完整提交。复核时才挂载前述显式写法的原生交付。

```bash
"${helper[@]}" --out "$work/helper-three" three --prepared "$work/helper-graph"
"${helper[@]}" --out "$work/helper-old" split --prepared "$work/helper-three" \
    --kit "$ARCHIVE/eg4-53278589939" --revision "$(git rev-parse d1bfd340)"
"${helper[@]}" --out "$work/helper-candidate" split --prepared "$work/helper-three" \
    --kit "$KIT" --revision "$CANDIDATE"
"${helper[@]}" --out "$work/helper-replay" compare --split --revision "$CANDIDATE" \
    --production "$work/helper-candidate" --explicit "$work/helper-native"
```

两种断线的首个候选诊断未必指出失效位置。单独从真实 Q0 导体沿允许的有向开关遍历，要求只失去预期的一支。再检查重复占用与反向写入的拒绝原因，不能用其他候选的通用错误代替。

```bash
"${helper[@]}" --out "$work/helper-faults" faults --prepared "$work/helper-three" \
    --production "$work/helper-candidate"
```

## 预登记：报告故障位置，不能只区分错误码

以 `027a71768` 的两份断线和 [connected-9](../connected/README.md) 的争写为原件，检查 [57a2f08a9 的候选提示](../../../../docs/stage-196-witness.md)。不改动原图与预算；新程序取独立的 Actions 构建。只读既有校准输入，新生产过程不挂载旧输出、旧日志或 TD。先交付正常稿，切换原有故障输入，撤回后重新交付。三次撤回的原生字节均应与对应正常稿、`b8f04b7f` 归档原稿一致。

1. 原图按使能开关从 Q0 正向遍历，确认只有预期分支不可达；从正常稿的实际路由另查所用末跳。要求原生失败保留搜索原因、无残缺交付，准确报告站点、逻辑端口、目的导线、禁用入边数量和正确的源线与开关。区分“引用一条例子”和“包含本工程原来所走的末跳”。首段进位有两条禁用入边，另一条不在原线上；只列后者不能算完整定位。不得把未切断的另一端误报为断开。
2. 从争写稿与正常包的唯一差异独立定位新增写位。还原该位对应的常量开关，检查它及首段都被正常稿实际使用。提示应准确给出配置位号、首段、开关名、有向接线和双方相反的取值，不得由搜索失败推断全图无解。只公开逐项结论，不公布地址或日志。
3. 不以提示文本不同替代正确性。旧版的两份断线诊断应完全相同，原争写也不包含位置；局部遗漏、无关位置与误导提示单列，缺一不通过。

在许可内主机使用前述 `ARCHIVE`、`KIT` 和 `CANDIDATE`。另需保留 `tdcarry/helper-three-1` 的三脚数据、`helper-candidate-1` 和 `connected-9` 的原生交付与首错。两步都只在断网隔离环境操作，第二步另外读取两份原交付和三种旧诊断。

```bash
witness=(taskset -c 3 python3 -B -m experiments.stage197.tdcarry.helper.witness --archive "$ARCHIVE")
"${witness[@]}" --out "$work/helper-witness" produce --kit "$KIT" --revision "$CANDIDATE"
"${witness[@]}" --out "$work/helper-locations" inspect --production "$work/helper-witness"
```

`report.json` 的 `same_prefix` 比较原版与候选提示之前的全部错误文字；跨版本文字变化单列，仍要求保留失败类别和搜索预算诊断。验收另按实际线路、位置和反向写值判定。若局部未定位，保留汇总并以非零状态退出。
