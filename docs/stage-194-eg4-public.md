# EG4 公开资料能定位逻辑块，尚不能定位开关位

2027-01-01 · [预登记判据](../experiments/stage194/eg4public/plan.md) · [制包与核对入口](../experiments/stage194/eg4public/README.md) · [YADAN 数字回放](stage-194-eg4.md)

**Project Tang 有一张容易漏看的公开位置图。** 它在 [`gh-pages` 修订 9c14c7bf](https://github.com/mmicko/prjtang/tree/9c14c7bfc7cf155355cf5bbc2401c93a3a11a23a)，并非主分支中的器件包。[索引](https://github.com/mmicko/prjtang/blob/9c14c7bfc7cf155355cf5bbc2401c93a3a11a23a/index.html)注明 2020-01-26 由 `ffce0134` 生成。[eagle_s20 图中的相邻两格](https://github.com/mmicko/prjtang/blob/9c14c7bfc7cf155355cf5bbc2401c93a3a11a23a/eagle_s20.html#L2420-L2429)正适合检查错误落点：

| 公开图坐标 | 同址标签 | 对应检查 |
| --- | --- | --- |
| x15y18 | `plb`、时钟脊 | 可以选作逻辑结构观察点，不能由此推定能接入哪根全局钟 |
| x16y18 | `pib`、DSP、时钟选择和时钟脊 | 不是 `plb`。把上一个逻辑块右移一格就不满足位置要求 |

全图 41 × 72 个格子，其中 2,450 个 `plb`、502 个 `pib`。按[安路 DS300 v3.9.8 第 4～7 页](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/技术文档/EG4/数据手册/DS300_Eagle_Datasheet.pdf#page=10)，每个 PFB 含两片 MSLICE、两片 LSLICE。若每个 `plb` 对应一个 PFB，推得 19,600 个 LUT、19,600 个 FF 和 156,800 位分布式 RAM，与[DS301 v2.7.8 表 1-1](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/技术文档/EG4/数据手册/DS301_EG4S20_Datasheet.pdf#page=5)一致。这个数量关系支持该解释，但不能证明具体裸片的坐标、连通性或配置顺序。

## 哪些选择真的会冲突

[局部描述](../experiments/stage194/eg4public/pfb/device.toml)使用六个可选模式实例，按功能给出 M0、M1、L2、L3 四个资源。两个 M 合成一张 LUT6 会同时占用 M0 与 M1；一个 L 就能实现同一张表。两片 L 合成一张 LUT7 后，唯一不与其争用的六输入方案是双 M。如果两个 M 也被占用，就不能在这里再放一张 LUT6。[Yosys #752](https://github.com/YosysHQ/yosys/pull/752)调整了不同输入数的综合估价；一个标量代价不能替代上述共用约束。

独立检查器从[公开原语模型](https://github.com/YosysHQ/yosys/blob/890d930490ade901aa9cd5f9406ac8a476d7964f/techlibs/anlogic/cells_sim.v#L130-L156)读取 LUT5、LUT6 的输入序，另以布尔方程逐行核对编制包。七输入按两张 LUT6 加一位选择验证；没有把七输入模型归给 Yosys。配置字段按**逻辑 INIT** 排成 24 字节的观察区。二选一关系用于验证逻辑分解，不声称这是器件内部的实际脚名、位序或实片地址。只检查互斥；未推定相容集合一定能引出信号、布通或满足时序。异步读分布式 RAM 模式另需写控制、数据通路和同址约束。

## 仍缺哪些可用数据

- **封装与位置。** [型号表](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/devices.json#L18-L45)能区分同为 QFN88 的两种 ID。[NG88 封装表](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/技术文档/EG4/数据手册/DS301_EG4S20_Datasheet.pdf#page=16)给出引脚能力，但没有从封装脚到这张图上每一根物理线的连接表。[附属测试仓库](https://github.com/mmicko/prjtang-test-cases/blob/338f257575f2b8cc81300d384e29af51a95d4e6e/makefile.inc#L1-L15)默认选 BG256；[其灯例](https://github.com/mmicko/prjtang-test-cases/blob/338f257575f2b8cc81300d384e29af51a95d4e6e/003-blinky/lichee_tang.adc)用 K14 与低有效 P13，不适用于 YADAN。
- **开关与配置。** 在所核对的主线、文档分支及测试仓库中，未找到可供生产的方向开关与配置位表。位置图未提供链接到逐类型位表的条目。[读取器](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/libtang/src/Database.cpp#L101-L157)需要的 `tilegrid.json` 还包括帧起点、位偏移和跨度，不能从 HTML 格子编号推出；还需各类型的 `bits.db`。公开的 [ISC 声明](https://github.com/mmicko/prjtang/blob/9c14c7bfc7cf155355cf5bbc2401c93a3a11a23a/COPYING)不能为未随仓库交付的外部数据授权。
- **其他公开入口。** [nextpnr 支持清单](https://github.com/YosysHQ/nextpnr)未列安路；[作者分支的 Anlogic 架构](https://github.com/mmicko/nextpnr/blob/c34235428381e515c370f9dd1d9dbac78c890f13/anlogic/arch.cc#L129-L186)有接口，枚举线和开关时却返回空集合。[Pluribus 的支持表](https://github.com/awto-au/pluribus/tree/1ceeb20c74a488006165758326a3c3f3f44f7259)把互连标为未完成；[Silinx 的公开调查](https://github.com/pmnmalo/Silinx/issues/2435)也区分综合输出和可用的布局布线。没有把这些项目或[尚未合入的提议](https://github.com/mmicko/prjtang/pull/8)当作可分发的器件包。

继续第 194 阶段需要来源和使用条件明确的逐位置实物映射、开关及控制位、默认配置、速度角模型、完整传输格式和独立解码。当前子图没有对应数据，引脚到引脚的物理实现、镜像生成、字节回读和实板均未执行。
