# 190 · 同钟 RAM 模式与位宽分银行

2027-01-01，基线 `78e594f1`。以下为实现前登记的公开判例。原 schema 2 无 RAM 声明，旧数据只能按
[第 175 阶段](../../../docs/stage-175.md#回读必须从镜像开始)和第 181 阶段的既有合同解释。
在 Actions 从仓库根执行 `cargo test --locked --test fabric_storage --test fabric_synth --test fabric_timing`。

## 从图像判定行为

独立的四行、四位有符号张量缓存，两个位宽为 2 的银行共享时钟、读写地址、使能和冲突模式；
外部到物理脚均为固定导线。地址 0～3 的初值分别为十六进制 9、A、4、7。每银行一个字节，
地址 i 的低、高位分别在 7−i、3−i，低银行先传。第三字节位 0 选择同址读旧（0）
或读掩码合并后新值（1），位 1、2 启用两个银行。模式位默认为 1，读旧必须显式清零。

| 只改一处 | 应在何处区分，如何恢复 |
| --- | --- |
| 原生生产读旧，再改读新，最后复原 | 独立读取实际三字节，依次为 `95 3c 06`、`95 3c 07`、`95 3c 06`。逐行检查初值。在第 0 行同时读写，数据 6、掩码 A，应交付 9 或 3，下次读都为 3。暂停读时只改存储，零掩码写不得改字。翻转模式或任一初值位必须检出 |
| 将最后一字 7 改为 F | 仅第二字节变化为 `3d`，恢复后回到 `3c`。检查 64 位以上的符号位和银行边界，禁止暗中补位或缩窄 |
| 保持名称不变，只改冲突、写极性、掩码极性、缺初始化或错深度 | 不能再用旧接法。缺反相资源时拒绝；有资源时核对实际反相和同址行为。仅能写整字的块不能冒充逐位写，未知初值不能按全零出图。恢复完整声明和设计后重试同一输出位置 |
| 共享单口写时保持输出，读写请求同时有效 | 同地址也必须拒绝；换成可证明互斥的同址读写才可映射。双地址端口改接错时钟的建立弧、重名脚、初始化位缺项、重复或越界须在描述编译时拒绝 |
| 并列给出同沿读旧与反沿写模式 | 两者均需进入映射选择；反沿写须寄存所有动态写脚，接受后改数据、使能和复位，停高再恢复，下降沿仍落地。按实际边沿计时；不得作同沿读新候选。用既有 `fabric_synth` 复核原 schema 1 同题 |
| 改优先档位、删必要弧 | 九档均保留原冲突语义。完整的合成时序表只适用于夹具；少一条必需弧不能通过严格选择 |

[Yosys 0.52 的存储限制](https://yosyshq.readthedocs.io/projects/yosys/en/v0.52/getting_started/example_synth.html#memory-blocks)和
[该版硬块定义](https://github.com/YosysHQ/yosys/blob/v0.52/techlibs/ice40/brams.txt)不能为同沿碰撞提供读旧保证；
[反相写钟模型](https://github.com/YosysHQ/yosys/blob/v0.52/techlibs/ice40/cells_sim.v#L1787-L1855)
与反相读钟不可混用。这是器件约束，不靠替换综合器版本规避。
[UP5K 实测读回偏差](../../../docs/stage-175.md#回读必须从镜像开始)和
[EG4 的 32 Kbit 写极性分歧](../../../docs/studies/fabric-eg4-yadan.md#让真实物理结构决定选择)
要求分别核对接受沿、物理写入和写脚极性。此处验证已声明的合成器件，不替 EG4 选择有争议的映射。

### 九档选择的额外区分

再给读旧行为提供一条占用较多的快速出口。两银行同时使用，第三字节位 3 由 0 改成 1，
不改变冲突模式。1,000 ps 时钟，输出最晚预算 50 ps，时钟插入与输出脚最多各 10 ps。
普通出口共用 2/10 份资源，时钟到数据最多 650 ps；快速出口共用 6/10，最多 50 ps。
两者的最差建立余量分别为 280、880 ps，保持和脉宽均不限制。按
[九档公式](../../../docs/studies/fabric-profiles.md)，面积三级均应选择普通出口（`06`），
均衡和时序六档均选快速出口（`0e`）。只删快速出口的一个掩码保持检查，时序 3 应改选普通出口；
两者均缺时须拒绝。恢复完整数据后重试同一交付位置。

## 从仓库根生成两种镜像

用本次 Actions 构建的单个 `xumi`。生产只需 [device.toml](device.toml) 和
[examples](examples/) 下的电路、引脚和初值。输出目录须不存在。

```sh
d=experiments/stage190/storage
xumi device check "$d"
xumi implement "$d/examples/tensor.xum" --device-data "$d" \
  --image "DATA=$d/examples/weights.hex" --pins "$d/examples/pins.json" \
  --opt area-3 --out compact
xumi implement "$d/examples/tensor.xum" --device-data "$d" \
  --image "DATA=$d/examples/weights.hex" --pins "$d/examples/pins.json" \
  --opt timing-3 --out quick
```

`compact/image.bit` 应为 `95 3c 06`，`quick/image.bit` 为 `95 3c 0e`。
在副本中把 `read_old` 改成 `read_new`，以新目录重跑，应为 `95 3c 07`。
[回归](../../../tests/fabric_storage.rs)从实际字节读取两块内容与模式，并核对
`report.json` 的 56 项检查：两银行共 20 个数据和控制输入、4 个外部输出各有建立和保持，
4 个时钟接收脚各有高低脉宽。映射级用另外的模式库检查单口互斥、反沿捕获和 66 位分银行，
不将其计为已布线工程。真实器件证据见[边界](../../../docs/stage-190-storage.md)。
