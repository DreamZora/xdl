# 开源工具怎样选择、连接和验证原语

对 Xumi 最有用的做法是让使用者看得见三件事。**我声明了什么行为，构建实际选了什么实现，映射后哪些证据支持这个选择。** 下面按这三个问题查上游源码和工程反馈。版本随链接给出，历史故障取自报告与修复，未在本地重跑。末节是 Xumi 提案。

## 替换实现时，能否保持调用点不变

[OpenTitan 的原语说明](https://opentitan.org/book/hw/ip/prim/index.html)把共用接口交给 FuseSoC 的虚拟核。查看修订 `e73a27b` 的 [Xilinx 绑定表](https://github.com/lowRISC/opentitan/blob/e73a27bade715c15bfb8e867dfc06d23c85257b4/hw/ip/prim_xilinx/prim_xilinx.core#L48-L66)，`clock_mux2` 选 Xilinx 实现，`flop_2sync` 明确选通用实现。后者的[文件清单](https://github.com/lowRISC/opentitan/blob/e73a27bade715c15bfb8e867dfc06d23c85257b4/hw/ip/prim_generic/prim_generic_flop_2sync.core#L6-L20)又依赖虚拟的 `flop`，在同一张表里解析到 Xilinx。排查综合结果要能展开整条依赖链。

选中了同一个包，还要看两种容易漏掉的输入。

- **实例参数。** [时钟选择器](https://github.com/lowRISC/opentitan/blob/e73a27bade715c15bfb8e867dfc06d23c85257b4/hw/ip/prim_xilinx/rtl/prim_clock_mux2.sv#L7-L34)默认实例化 `BUFGMUX`，打开 `NoFpgaBufG` 后变成组合选择。两条分支的时钟资源、切换条件和时序约束需要分开核对。
- **构建用途。** [两级同步器](https://github.com/lowRISC/opentitan/blob/e73a27bade715c15bfb8e867dfc06d23c85257b4/hw/ip/prim_generic/rtl/prim_flop_2sync.sv#L7-L57)在定义 `SIMULATION` 时插入可配置的随机延迟模块，否则输入直达第一级。重放失败应记录宏、参数、仿真模型和随机种子。带扰动的验证按协议验收，固定拍数对照使用确定性模型。

[FuseSoC 2.4.7 的实现](https://github.com/olofk/fusesoc/blob/2.4.7/fusesoc/coremanager.py#L190-L227)拒绝在映射项里指定版本，也检查递归和重复来源。没有具体实现依赖来确定选择时，求解器可能[选完再警告选择不确定](https://github.com/olofk/fusesoc/blob/2.4.7/fusesoc/coremanager.py#L374-L406)。Xumi 可借鉴显式映射，另外锁定解析后的版本和内容。两个包同时满足一个未指定实现的请求且无法唯一选择时，列出候选及配置位置，避免依赖扫描顺序。

## 原语带来的约束究竟落在哪个引脚

Amaranth v0.5.8 的 [Instance](https://github.com/amaranth-lang/amaranth/blob/v0.5.8/amaranth/hdl/_ir.py#L318-L362)分开接收参数、属性和有方向的端口。[FFSynchronizer](https://github.com/amaranth-lang/amaranth/blob/v0.5.8/amaranth/lib/cdc.py#L92-L111)优先交给平台实现。通用实现遇到无法兑现的最大输入延迟要求会拒绝展开。这为 Xumi 提供了两种入口的范例，既能直接点名外部单元，也能只声明同步行为和约束。

[用户报告 #721](https://github.com/amaranth-lang/amaranth/issues/721)用 5 ns 和 5.01 ns 两路时钟复现复位同步问题。用户在 Vivado 图中看到两级间多了 LUT，复位源还有路径到第二级 D。手动简化后仍需处理异步预置引脚的恢复时间检查。[修复 #1091](https://github.com/amaranth-lang/amaranth/pull/1091)改为显式串联 FDPE，并把相关例外或最大延迟定位到 PRE。对照[平台实现](https://github.com/amaranth-lang/amaranth/blob/v0.5.8/amaranth/vendor/_xilinx.py#L1235-L1297)与[综合后 Tcl](https://github.com/amaranth-lang/amaranth/blob/v0.5.8/amaranth/vendor/_xilinx.py#L593-L614)可见，普通数据同步器标记首级，异步同步器单独匹配 PRE。该修复适用于特定结构，不能推广成对任意复位路径的豁免。

另有两条工程反馈可用来设计排查界面。

| 反馈及证据边界 | Xumi 可显示的内容 |
| --- | --- |
| [OpenTitan #23556](https://github.com/lowRISC/opentitan/issues/23556) 中有贡献者担心改用 XPM 后逐实例生成的 `set_false_path` 数量太大，提出给自有实现加 `ASYNC_REG` 的方案。这是成本顾虑，未给实测数据。 | 按包、实例和约束来源统计生成条数、实际命中引脚、重叠范围与工具读取耗时。分别列出放置属性和时序例外。 |
| [Amaranth #641](https://github.com/amaranth-lang/amaranth/issues/641) 中用户据 ISE 实例属性怀疑 UCF 设置丢失。维护者指出 `DIFF_TERM` 和 `IOSTANDARD` 可在 `top_par_pad.txt` 核对，示例中切换 `IBUF_LOW_PWR` 也未改变位流。此单按问题咨询关闭。 | 区分源码请求、已写入约束、工具已接收、实现报告已核实。链接最终管脚报告的对应行，缺乏证据时标明未核实。 |

## 为什么匹配上了 RAM 仍可能写不进去

Yosys v0.52 的 [iCE40 综合流程](https://github.com/YosysHQ/yosys/blob/v0.52/techlibs/ice40/synth_ice40.cc#L354-L368)提供了两层可扩展接口。

1. **描述能力。** `memory_libmap` 读取[器件表](https://github.com/YosysHQ/yosys/blob/v0.52/techlibs/ice40/brams.txt#L1-L23)，该表只有 16 位写模式声明独立的逐位使能。库格式还区分[同端口读写](https://github.com/YosysHQ/yosys/blob/v0.52/passes/memory/memlib.md#L359-L374)与[跨端口同址读写](https://github.com/YosysHQ/yosys/blob/v0.52/passes/memory/memlib.md#L429-L442)。前者的 `no_change` 保持输出，`old` 取被写地址的旧内容。两者可能不同。[候选调试输出](https://github.com/YosysHQ/yosys/blob/v0.52/passes/memory/memory_libmap.cc#L380-L426)列出额外逻辑、复制和复用成本。
2. **适配物理接口。** `techmap` 使用[映射模板](https://github.com/YosysHQ/yosys/blob/v0.52/techlibs/ice40/brams_map.v#L162-L215)重排 16 位写数据与写使能，对使能取反生成 MASK，按读写边沿组合选择四种 RAM 单元。可对照[仿真模型](https://github.com/YosysHQ/yosys/blob/v0.52/techlibs/ice40/cells_sim.v#L1631-L1656)的低有效掩码。边沿可选意味着每个端口能选择一种边沿，不能据此声明单端口双沿更新。

[Gowin 用户报告 #5688](https://github.com/YosysHQ/yosys/issues/5688)给出另一系列的 1024 × 16 双端口案例。初值能读，运行时写入却被丢弃。[v0.62 的模板](https://github.com/YosysHQ/yosys/blob/v0.62/techlibs/gowin/brams_map.v#L208-L209)误把 B 口的写使能接到 A 口的 ADA。该例 B 口只读，使能恒零。[v0.63](https://github.com/YosysHQ/yosys/blob/v0.63/techlibs/gowin/brams_map.v#L208-L209)已修复。[修复说明](https://github.com/YosysHQ/yosys/pull/5696)解释了[回归测试](https://github.com/YosysHQ/yosys/blob/v0.63/tests/arch/gowin/bug5688.ys#L29-L31)为何先拆分总线再追踪扇入，整条总线的其他位可能掩盖错误。只检查单元名称、数量和端口宽度都会漏掉这类故障。

## 给 Xumi 的最小验收集

- **第三方包。** 用同一源例接入一个项目自有的原语包，全程不改编译器。打乱搜索顺序、删除仿真模型、只改间接依赖或宏。检查选择、缺失诊断、缓存失效与干净构建一致。没有行为模型时仍可单独评估综合，禁止以输出恒零冒充仿真通过。
- **复位同步。** 两级结构检查第一级 Q 直连第二级 D，针对两级 PRE 声明的规则应命中两个 PRE，不能切掉级间数据检查。故意把选择器改为整个单元，要求报告多出的端点及声明出处。
- **掩码存储。** 将 [Xumi Ram](../../examples/storage/ram.xum) 取 `W=16`。先写地址 A 为 `0x1234`，B 为 `0xCAFE`，读 B 后同拍读写 A，用 `mask=0x000F` 写入 `0xABCD`。按[现有同步读语义](../storage.md)，`read_old` 得 `0x1234`，`read_new` 得 `0x123D`。若误用保持输出的原语会得到 `0xCAFE`。另测 `read_now` 组合读，沿前为 `0x1234`，沿后为 `0x123D`。下一次单读 A 均应得到 `0x123D`。再逐位移动掩码并翻转对应位，分别验收行为模型和映射后网表。若目标未承诺冲突行为，报告补偿逻辑或拒绝绑定。
