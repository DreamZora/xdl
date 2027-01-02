# 194 · 从两个外围选择器追到两片扇区

2027-01-02 UTC，基线 `11df2ab2`。沿用[料号与来源锁](plan.md)、[CRAM 独立回放](cv-bank-plan.md)和[双层列校验](cv-transport-plan.md)。增加 [Mistral 665cb3c2](https://github.com/Ravenslofty/mistral/tree/665cb3c249458018d34f9edac6fdccd43fe797c4) 公开数据中的 PRAM，原生程序不调用 Mistral 或外部 EDA。

## 边界和硬件预期

- [U23 焊球](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/sx120f-pkg.txt) V11（3B）和 Y13（4A）对应 GPIO.032.000.0、GPIO.056.000.0。核对 [COMBOUT 去向](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/sx120f-p2p.txt)及[时钟表](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/sx120f-cmux.txt#L73-L78)，两者在 CMUXCR.005.000 分别接 CLKPIN.0、.2，不能套用其他 CMUX 的编号。[输出](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/sx120f-p2r.txt#L1-L4) 2 和 5 对应 RCLK.000.018 的 0018 和 0021。
- [输出反相](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/docs/gendoc/cmuxcr-dp2r.rst)为 `?`，没有这两条 RCLK 的独立驱动极性依据。图中**分开**表示驱动前的选源与 RCLK 输出之后的电平。交付后按实例号核对选源和扇区，不跨缺口接同相边，也不从接脚直接驱动用户时钟。GPIO 的组合输出用片内名称，缺输入启用、电气、速度角或真实驱动时不得推断焊球到 TCLK 的波形。[Mistral #17](https://github.com/Ravenslofty/mistral/issues/17) 是另一型号的失效记录，不用能解码来证明芯片启动。
- [PRAM 列 0 的 0…111](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/sx120f-pram.txt#L1) 属 CMUXCR.005.000。对照[主选择矩阵](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/docs/gendoc/cmuxcr-links.rst#L20)、[实际位序](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/cmuxc-mux.txt)和[默认值](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/docs/gendoc/cmuxcr-dmux.rst)；按第 2、5 路绑定，不能把表行号压到 0、1。主码 8，预选码 0→CLKPIN.0，1→CLKPIN.2，使能模式 3→VCC，启动字段码 0→数值 1。两处预选位号是 20、56；主选择、使能和上电位需一起核对。其他四路主码 15，六路使能按默认 3，四组 ICLK 选择保留 31。没有定义的位不赋予电气含义。
- 以同一编制包独立交付双源、单源扇出、换接、换水平分支、改跨区数据入口与撤回。只换两路预选时，PRAM 数据只允许翻转 20、56 的相应子集，CRAM 含校验与同修订 `base-crossing` 完全相同。只换 RCLK 或西侧 GIN 应保持 PRAM，CRAM 必须与原 `swap-crossing`、`source-crossing` 分别一致。读取器从字节推回两路静态选择、SCLK 码 2 和 4、两条 HCLK、三个 TCLK、两路 H3，再与实际布局对账。单源共用的是同一个 COMBOUT；没有两份独立的输入电平。另送原 `base-pair`，第 2、5 路都不用，主码应恢复 15。

## 传输和反例

按 [SX120F 几何](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cvd-sx120f.cc#L32-L52)及[未压缩格式](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-files.cc#L119-L202)实发 43 × 916 字节 PRAM 和 7,605 × 916 字节 CRAM，共 7,005,568 字节。PRAM 每页 4 字节头、227 个小端 32 位字、2 字节零间隙、前 914 字节的 CRC16/MODBUS。只有**末页**前缀为 `2a c5 01 00`，首 42 页均为零头。最长列 9,669 位，列 k 的位 i 在整个数据区第 `9668−i` 个字的位 k，末尾多出 92 个空字。故两处预选位置分别是该段字节 38,932 和 38,788 的最低位。使用零基编号。按[上游文件格式修复](https://github.com/Ravenslofty/mistral/commit/e48ce11bcd1007083f41db9cf1e5d0040cc15a65)，这里不带 1,020 字节 ORAM，不含压缩和尾部，不作 RBF 使用。

1. 从锁定源表独立核对编制的选源与默认写入，包括零位；按[原断路风险](../../../docs/studies/pir-regressions.md)禁掉一条实际用到的上游入口，要求生产拒绝、无半包。用焊球名替换片内名也须拒绝。恢复后网表、布局、字节一致。
2. 独立读取每页和每个配置列。另给测试副本在 43 页和 15 个有数据的列写不与真实字段重叠的区分标志，核对倒序位置与末端填充；不作为器件事实。破坏末页标志、间隙、校验和页数，独立检查与原生 `device inspect` 均需拒绝。
3. 翻转预选、主选择、使能、上电字段，再重算 CRC，格式应能读到真正的位值，行为检查须拒绝。另改错 SCLK 或 HCLK 来源，不能靠局部选择码合法而通过；还原后复查。

手动 Actions `validation=pir`。接在同修订 `cv_transport` 后运行 `python3 -B -m experiments.stage194.targets.cv_periphery target/release/xumi "$RUNNER_TEMP/hardware/cv-periphery"`。前一目录只供验收端使用，不挂给生产端。
