# 真实 EG4 的两个 9 位全积能否共用一个乘法器？

2027-01-02 UTC，起点 `2bc73e56`。TD 2026.2_SP1（6.2.3.218141），EG4S20NG88，NA，种子 1，单线程。仅在维护者授权的离线对照环境运行，原始输出留在本机。器件仅供数字实验，不是 YADAN 接线，未连接板卡。模型与首次错误按[原判据](../../../docs/stage-190-dsp.md)分项核对。

## 预登记

[DS300 v3.9.8 §2.5](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/技术文档/EG4/数据手册/DS300_Eagle_Datasheet.pdf#page=38)图 2-5-4 和表 2-5-1 给出 1×18 或 2×9 两种方式。A 和 B 符号控制相互独立，但同一侧的两个半块共用一条控制。输出寄存器与输入寄存器共钟。不能用逻辑乘号数代替真实块数。

1. 令 x、y、b 各 9 位，输出低半为 x×b，高半为 y×b。**共享 b 的物理输入**，不共享符号含义；63 个实际封装脚可同时保留两份 18 位全积，没有未观察的结果位。以同输入重新解释成 {y,x} × {b,b} 的单份 18 位全积作为宽模式对照。先按[UG301 v1.5 §17](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/技术文档/EG4/使用指南/8fh487dsjhwre78gion3q4/UG301_EAGLE%20Series%20FPGA%20Libraries%20Guide%20for%20HDL%20Designs.pdf)指定硬乘、明确输入与输出无寄存，分别请求两路无符号、两路补码、两种只改一路的混合符号以及宽模式。手册所列 18 位参数不能据此断定本版接受 9 位请求。不接受时保留首错，再按 SWUG106 §4.2.19 对乘积本身设置 `dsp_style`，不将乘加输出上的无效属性视为硬约束。
2. 同号允许共放，是否真的共放以物理位置、输入输出端点、模式和符号控制证明；未共放报告事实，不推断硬件不能共放。异号不得不经转换直接共用该控制。若使用补零、符号扩展或辅助逻辑，要单独解释真实驱动。宽模式不能当作两路并行。另验可同时保留全积的两路输出寄存、单路寄存和相反使能；有无多出一拍分别以最终网表和输入时钟、使能时序验证。旧模式撤回应恢复原接线、配置与结果。不同位置或路由的配置差不归因于一个模式位。
3. [Xumi 同机对照](https://github.com/DreamZora/xumi/actions/runs/53226184791)固定 `82d32371`。用已有[双路与宽积](../../stage190/products/examples/lanes.xum)与独立整数预期，令 0、1、2、255、256、257、510、511 分别占据每个输入，共 512 组，对照最高位、两路次序和全积。x=511、y=256、b=2 时，无符号为 (1022,512)，两路有符号按 18 位编码为 (262142,261632)。错换通道、符号反转、缩窄最高位必须检出，恢复后原题通过。注册时先令有效使能采入非零数据，再关使能换输入、重新打开；混合延迟时只允许指定端保持。
4. [Yosys 的 F39 反例](../../../docs/stage-59packed.md)提醒打包通过仍可能变成恒零；[PIR 上游风险](../../../docs/studies/pir-regressions.md)要求逐脚看正反沿和漏约束。核对综合后和布线后全部端点及真实 DSP 引脚、对应 SDF 内部弧和整文件传输校验。删一个有效输出、破坏高位接线、改变一处时序证据都须被拒绝。只在已解释的数据边界恢复物理输出；不把本机对照当作完整硅模型、时序签核或自研位流。

## 同址控制与独立原生预测

`8bd08fc7` 十次逻辑原语均生成输出。首次观察：各层的 DSP 数量一致，同号 1、异号 2；双路同使能开输出寄存后 #gclk 为 0，出现 RTCLK-5079。先保留该结果，再只在寄存三题插入 UG301 §3 的 EG_LOGIC_BUFG，检查真实网表和时序。原始时序报告的组合弧集合为每个 18 位输入序号 i 到输出 j≥i；双路还要限定本半块，因此上半多出 72 个乘法不可能依赖的脚对。保留实际报告并校验逐脚，不把弧的存在当作功能依赖。寄存器题单独检查有效沿、使能极性与被吸收的位数。

四个同址组合稿的 PNL（只统一宽模式实例名）与连线相同，换同号模式仅发生两位变化，宽窄仅一位。该观察不足以区分哪一个符号控制 A。[Yosys 物理接口](https://github.com/YosysHQ/yosys/blob/890d930490ade901aa9cd5f9406ac8a476d7964f/techlibs/anlogic/eagle_bb.v)列出 `EG_PHY_MULT18` 单独的 SIGNEDAMUX、SIGNEDBMUX；这里只用公开黑盒的端口作输入，不把它当作执行模型。

1. 用相同的引脚和数据通路直接例化该单元；单独改变 SIGNEDAMUX、SIGNEDBMUX 和 MODE，核实三份变化集合各含 1 位且互不相交。只在路由、位置、其他属性均相符时定位字段，保留真实极性。交叉核对全部 A/B 的四种组合，窄无符号→窄有符号→宽有符号→宽无符号→撤回，已有普通逻辑例化作案例。注：两路同时使用不同符号的 A 和 B 并不等于两路之间符号不同。
2. 先用原有[声明](../../stage190/products/device.toml)的左右资源和 9/18 位乘法关系，替换三份固定写和主帧协议，删除没有来源的使能位。只把刚才的受控字段和引脚描述交给固定的原生程序，不给厂家镜像、工程或位流外围。原生与 TD 的有效位值与所有主帧负载相邻差应一致；异号在只有一个物理块时拒绝，恢复后通过。另验两个实物单元的异号落点。未确定逐开关位置时，不从局部相同推断整片映射。
3. 独立未见对照：先生成原生项目，再在同一位置重做一组新物理对照。若 A、B 共用符号已被区分，则宽模式也单独只改一侧，四个组合和还原均应按预登记预测变化。另保留错交换两个符号控制、漏一个模式位和末帧错误，均须拒绝，恢复后逐一通过。原实物没有四个独立数据源，测试范围限于所述端点。

`386373e1` 第一次物理单元报告 HDL-5317，未接 signeda。即便输出看起来符合预期，也不能据默认 SOURCEAMUX 的 SIG 推断普通输入已选。按 DS300 表 2-5-2 将两路 SOURCE 接 1，不用的独立符号、级联和时钟输入明接 0、复位明接 1。保留首轮警告；显式全局缓冲的三个寄存对照无此问题。所有后续物理组用相同接法重新校准。Xumi 的 `smul`、`umul` 对完整 18 位变量只有双补码和双无符号两个输入语义；单侧符号的两份未见稿使用独立读取器按三个已识别字段先预测，再与 TD 实物对照，不会假称源语言直接生成这两份。Xumi 实际生成四种同号宽窄稿，另检验异号两稿的单块拒绝与恢复。

## 实测后的互连判据

[首轮读取](evidence/0b54c156/summary.json)核对了 DSP 的输入输出脚、物理使能和采样沿、寄存器与组合弧、每份主帧和八处故障。追加核查：从已布线网表独立重建每一条驱动到接收脚的连接，包括焊盘、全局缓冲、使能和时钟。SDF 的 1 ps 时间单位及内部端点必须一致；删一条实际互连必须拒绝，恢复后全等。特别分开两种时钟布线，不能把零时延直接当作已签核。原 36 个结果位全部保留。两个混合符号输入都要在未增设额外逻辑的情况下定位到两处物理实例。

## 在已授权的同机环境复跑

[实测结论和边界](../../../docs/stage-194-eg4-dsp.md) · [含逐脚互连的汇总](evidence/36ac3898/summary.json)。沿用[本机条件](../../../docs/stage-197-td.md#一次只收一个样本)，令 TD_ROOT、TD_LICENSE_DIR 指向已安装、已配置的目录，KIT 是 [Actions 53226184791](https://github.com/DreamZora/xumi/actions/runs/53226184791) 的 pir-linux-x86_64 解包根，PRIVATE 是未占用的私有路径。每个 TD 子进程单独断网、只读挂入安装和授权，Xumi 输入不挂 TD。先生成全部原生结果，再运行最后四份独立对照。

```bash
set -eu
umask 077
mkdir "$PRIVATE"
capture() {
    taskset -c 9 python3 -B -m experiments.stage197.tddsp \
        --td-root "$TD_ROOT" --license-dir "$TD_LICENSE_DIR" --out "$PRIVATE/$1" --cases "${@:2}"
}
capture logic uu ss su us wide wide_signed pair first opposite restore
capture clocked global_pair global_first global_opposite
capture direct raw_00 raw_10 raw_01 raw_11 full_00
common=(--kit "$KIT" --direct "$PRIVATE/direct")
taskset -c 9 python3 -B -m experiments.stage197.tddsp.compare "${common[@]}" --out "$PRIVATE/prepared"
capture held full_10 full_01 full_11 raw_restore
taskset -c 9 python3 -B -m experiments.stage197.tddsp.compare "${common[@]}" --out "$PRIVATE/check" \
    --logic "$PRIVATE/logic" --clocked "$PRIVATE/clocked" \
    --held "$PRIVATE/held" --prepared "$PRIVATE/prepared"
```

核对 `check/summary.json`；首轮原件在本机的 `8bd08fc7`（logic）、`386373e1`（取三项 global_*）、`b54ddd4a`（direct）、`66db4ec4`（prepared）、`held` 和 `36ac3898`。不复用 `386373e1` 的未接脚物理样本。只允许将不含原始资料的聚合数据入库；校准位址、厂商输出和所有设计对应的私有模型不得上传。

[追加逻辑网复查](evidence/5bdf7000/summary.json)：`5bdf7000` 沿用以上原件，在独立的新目录执行最后一步，检查逻辑例化的五份同址稿除实例名、宽度和符号外的 PNL 全等。不能将这组与直接物理例化的全部外围混为一套。
