# 只换器件数据，能走到哪一步？

2027-01-01 · Xumi `252ec078` · 上游格式、源码与历史故障调研。下文的微例是建议判据，未运行器件流程。

**只有新器件的硬件行为、资源约束和编码规则都能用已有机制表达，才能只换数据。** 建议冻结同一份 `xumi`，再让另一位作者只交器件数据。分别验收资源图、合法布局布线、配置位和器件镜像。缺哪一层就报告哪一层，不从上一层推断。

## 开源工具把哪些规则留在了代码里

**VTR/VPR：可以用数据描述打包和互连。** [VTR 9.0.0-dev 架构说明](https://docs.verilogtorouting.org/en/latest/arch/reference/)用 `pb_type` 的互斥模式表示一个 LUT6 或两个 LUT5，用 `pack_pattern` 指示哪些网表单元应成组。进位链中间再接一个负载，只有硬件确有通往普通布线的出口，才能允许这种额外扇出。[路由资源图](https://docs.verilogtorouting.org/en/latest/vpr/file_formats/)也可由外部提供。但打包、布局、布线忽略配置特征（FASM）注解；[genfasm](https://docs.verilogtorouting.org/en/latest/utils/fasm/)事后才根据实际选择发出特征，未使用的参数映射不会告警。把共享位冲突只写在输出注解里，搜索时就无法排除这条路。

**FPGA Interchange：器件资源与设计结果分开。** [DeviceResources](https://github.com/chipsalliance/fpga-interchange-schema/blob/c985b4648e66414b250261c1ba4cbe45a2971b1c/interchange/DeviceResources.capnp)能表达依参数变化的逻辑脚到物理单元（BEL）脚映射、宏展开、站点和瓦片状态约束、共享 LUT 真值位区间及延迟角。[PhysicalNetlist](https://github.com/chipsalliance/fpga-interchange-schema/blob/c985b4648e66414b250261c1ba4cbe45a2971b1c/interchange/PhysicalNetlist.capnp#L82-L142)另存每条网的路由树和未接通分支。要从这两者和逻辑网表发出 FASM，[参考生成器](https://github.com/chipsalliance/python-fpga-interchange/blob/04a02101d1f7f03a2d33716192fb478e1e8605af/fpga_interchange/fasm_generator.py#L23-L45)仍按系列选择 XC7 或 Nexus 代码。

一个已修复的反例说明为何**布线也会消耗逻辑资源**。[站内开关与跨站直通](https://github.com/chipsalliance/fpga-interchange-schema/blob/c985b4648e66414b250261c1ba4cbe45a2971b1c/docs/device_resources.md#use-of-site-pips)都可借用 LUT。若站内先把 LUT 当导线，后续全局路由却只看到空闲的逻辑位置，就可能在同一块真值存储上要求另一种函数。[原故障 #76](https://github.com/chipsalliance/python-fpga-interchange/issues/76)涉及 O5、O6 两路；[nextpnr #706](https://github.com/YosysHQ/nextpnr/pull/706)把站内直通记录交给全局路由，排除真值冲突的路径。

**nextpnr：数据库复用与规则复用是两件事。** [generic](https://github.com/YosysHQ/nextpnr/blob/77c7f3e418a1ebae2cb3f4b45a6f496a13a747b8/docs/generic.md#L1-L12)由 Python 或 Viaduct C++ API 建图；[Himbächel](https://github.com/YosysHQ/nextpnr/blob/77c7f3e418a1ebae2cb3f4b45a6f496a13a747b8/docs/himbaechel.md#L3-L24)按瓦片类型复用开关表，将跨瓦片相连的线段合为节点，离线生成去重数据库。已有后端可用同一套规则处理多种料号，但[架构接口](https://github.com/YosysHQ/nextpnr/blob/77c7f3e418a1ebae2cb3f4b45a6f496a13a747b8/himbaechel/himbaechel_api.h#L34-L96)仍有运行期 C++ 合法性检查。例如 [Gowin 后端](https://github.com/YosysHQ/nextpnr/blob/77c7f3e418a1ebae2cb3f4b45a6f496a13a747b8/himbaechel/uarch/gowin/gowin.cc#L1311-L1366)检查相邻触发器的 CLK、CE、LSR 是否分别同网。简单互斥会误拒合法组合，只计槽位又会放过错接。

**OpenFPGA：协议已知时，数据可以驱动到加载序列。** 1.3.0 的[物理绑定](https://openfpga.readthedocs.io/en/stable/manual/arch_lang/annotate_vpr_arch/)明确操作模式对应的物理块、引脚与模式位；[生成流程](https://openfpga.readthedocs.io/en/stable/manual/openfpga_shell/openfpga_commands/fpga_bitstream_commands/)先按物理模式重新打包，得到配置位数据库，再按[扫描链或帧地址等协议](https://openfpga.readthedocs.io/en/stable/manual/file_formats/fabric_bitstream/)排成加载序列。这适用于所建模的结构。即使只做省零优化，也必须先确认配置存储可复位到相应值；不能从 VPR 布线结果推定商用器件的上电或传输协议。

## 从配置特征到真实镜像还差什么

以 Project X-Ray `c9f02d85` 的 7 系列路径为例，三步都能改变实际写入：

1. **解释特征。** [FASM 规范](https://fasm.readthedocs.io/en/latest/specification/line.html)规定特征值 1 可以同时要求置位和清位，值 0 不改默认配置。[Xumi 的参数位](../../src/fabric/configure.rs#L6-L18)为 0 时却会对映射中的每项写入取反。假设默认 `00`，启用某特征要求 `01`，不启用应保持 `00`；直接当作参数会写成 `10`。不能把这两种零混为一谈。
2. **补全整组配置。** [fasm2frames](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/utils/fasm2frames.py#L171-L250)补入料号必需特征；指定料号时，若某 I/O 组出现 `STEPDOWN`，还向同组未用的 IOB33 站点与 HCLK_IOI3 写入相应特征。只遍历设计所用单元会漏写。
3. **编码帧与命令。** [xc7frames2bit](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/tools/xc7frames2bit.cc#L38-L69)在[读帧时更新纠错位](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/include/prjxray/xilinx/frames.h#L51-L96)，[跨块类型、上下半区、行及末尾插入两帧零](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/include/prjxray/xilinx/configuration.h#L73-L97)，再组装配置包。按[帧内 ECC 算法](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/xilinx/xc7series/ecc.cc#L18-L62)手算：101 个 32 位字中 `word[0] = 1`，其余全零。初得 `0x1320`，低 12 位有三个 1，故与 `0x1000` 异或；`word[50]` 的低 13 位应写为 `0x0320`。这是帧内派生位，不能用[现有帧尾 CRC](../../experiments/fabric/encoding.md)代替。

## 建议给 Xumi 数据作者的判错题

[现有接口](../../src/fabric/mod.rs#L38-L103)已有互斥资源、引脚、站点与开关写入、延迟和编码配方；[配置复查](../../src/fabric/configure.rs#L151-L174)还检查未选却导通的开关。能直接展开到这些事实的规则优先沿用。下表是新增表达力的候选，字段名不代表现行语法。

| 需要描述的事实 | 一次只改一处，检查最早偏差 |
| --- | --- |
| 模式的 `pin_map`、真值地址位序、必填参数 | `x & !y` 在低位输入为 x 时真值为 `0x2`，改为 y 后应为 `0x4`；穷举四组输入。漏掉必填映射在读包时拒绝。 |
| 站点和开关共同占用的资源、控制组 `same_net`、专线出口 | 控制信号分别同网的两个兼容触发器能共放，单改使能网须分开；进位旁接负载必须有出口；站内与跨站直通要求同一真值位分别取 0 和 1 时须改路或拒绝。 |
| 按组声明成员、触发条件和 `set / clear / 无写入` | 两组各留一个空 I/O，仅第一组触发，检查第一组空位及组控制位，第二组保持默认。再令另一条规则反写同一位，报告位地址和两个来源，不能以后写覆盖。 |
| 帧地址序列、边界填充、派生位覆盖区与目标区、复位前提 | 同行相邻帧不插零，跨行补两帧；用上面的单位置位例检查 ECC。删一帧填充或翻转纠错位，独立读回必须发现；缺少复位保证不得省零。 |

规则限定为有限表、明确作用域和原生支持的运算；不能靠包内脚本、厂商分支或预制镜像填空。微例只检查规则。要认定新器件支持，还须用[隔离生产与独立解码](../../.github/targets/README.md)从实际镜像恢复引脚、互连和状态行为，按料号、封装、速度级与模式另列时序覆盖。
