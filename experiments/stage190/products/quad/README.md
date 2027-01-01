# 单个物理乘法口不提供最高位

2027-01-01，基线 `1385929f`。输入和独立验收规则先于实现提交。[Ti60 v3.7 第 9 页](https://www.efinixinc.com/docs/titanium60-ds-v3.7.pdf#page=9)的四路模式包含一路 7×6 和三路 4×4；7×6 的物理口只有 12 位，同一块的各通道共用符号控制。[Quantum Titanium Primitives v2.0 第 40 页](https://www.efinixinc.com/docs/efinity-quantum-ti-primitives-ug-v2.0.pdf#page=40)进一步区分 `P_EXT=ALIGN_RIGHT` 删最高位和 `ALIGN_LEFT` 删最低位。**只有前者等于取低 12 位。** 下列试验用自建直连器件，另三路只引出各自完整 8 位乘积，不复现厂商的 12 位扩展、加法、移位或输出总线。没有据此推定厂家配置位、时序、板级连接或实片模式可用性。

## 先验条件

- 源码仍用 `umul`、`smul` 得 13 位全积，只在明确取 `slice(product,11,0)` 的节点才允许绑定物理低 12 位站点。原整积或另一条读取最高位的路径不得改成零。对 `127×63`，全积为 8001，低 12 位为 3905，高 12 位为 4000；相同输入位型按补码为 `(-1)×(-1)=1`。另外用 `64×32` 区分相同低位但补码溢出的情况。输出不足、换取高位或增加全积观察者，在本题无通用逻辑的设备上不得交付。若另有全积硬件，两个结果都要核对，保留由完整乘积切片的原候选。
- [Yosys #6252](https://github.com/YosysHQ/yosys/issues/6252) 报告 0.69+154 在吸收带使能的乘积寄存器时丢失高位；[修复 #6731](https://github.com/YosysHQ/yosys/pull/6731) 说明移入硬块前还要处理被复制的位。此处不吸收寄存器、进位链、预加或反馈。对同一乘积另接原高位和寄存器，保留两条独立路径。[PIR 上游判据](../../../../docs/studies/pir-regressions.md)中的共享控制故障也在范围内：不能用按位重命名掩盖异号、唯一出口或连线冲突。
- 新器件属性 `low_bits` 明确声明 1…全积宽减一。未声明时仍要求完整引脚。错宽、假冒全积、空结果、预加、积后加、寄存和级联误配都在制包前拒绝。物理口序按最低位在前，仅交换两个 Q 脚后旧绑定拒绝，撤回恢复。额外用非 7×6 的通道及超过 64 位的低位切片，防止宽度特化或因主机字长截断。

## 从一个字节独立解码

[输入](quad.xum)将四路 A、B 分别拼成 19、18 位，Q 从低至高为 8、8、8、12 位。每路低位接低号脚。[器件](device.toml)一字节中位 0…3 分别为四个使能，位 4 选择补码，5…7 保留为零。各站点在同一位 4 提交符号要求；只改一路解释必冲突。无符号、补码、撤回的有效字节分别为 `0f`、`1f`、`0f`。从字节与固定接线恢复行为，分别穷举 7×6 的 8,192 组及三组 4×4 的各 256 组，按数学整数解释再取余。翻转使能、符号位或保留位都必须检出。独立读回后才查实际网表的每个脚、有无额外状态及资源数。对照中不把签名或网表当作物理使能的依据。

在仓库根用 Actions 构建的单个 `xumi`，目标目录须不存在：

```sh
d=experiments/stage190/products/quad
xumi implement "$d/quad.xum" --device-data "$d" --pins "$d/pins.json" --out target/quad-u
xumi implement "$d/quad.xum" --device-data "$d" --pins "$d/pins.json" -P MAIN=true -P SMALL=true --out target/quad-s
```

GitHub Actions 手动选择 `validation=pir` 跑 `cargo test --locked --test fabric_dsp` 与全部物理映射反例。两份解包程序的独立验收用 `validation=physical-kits`，查 `physical/features/truncated.json`。数据无时序角，不能进行九档签核；显式选档应拒绝。
