# 按位宽生成计数树与位重排

要把输入位序反转或交换完整字节，先看[按组重排](rewire/README.md)。若要统计字节使能、确定两端空槽并检查是否独热，可运行 [lane_audit](lane_audit.xum)：

```sh
d=experiments/stage110/bits
target/release/xumi "$d/lane_audit.xum" --library-root "$d/lib" -P W=65 --emit sv
```

[试用库](lib/counts/coding.xum)通过 `import counts.coding` 引入。三个模块均无状态，零拍组合逻辑，无副作用，正整数位宽只受通用工具容量限制。按需例化；只判断是否有任一位或全部位置位时，直接比较输入更简单。

- [pop_count](lib/counts/pop_count.xum)：W 位输入，输出 `$uint_bits(W)` 位，能表示全一时的 W。完全二叉树用 W 到 2W−1 的叶子，浅层叶子补一位再与同层加法结果相加。已有计数时，最低位就是偶校验位。
- [zero_count](lib/counts/zero_count.xum)：从两端各按距离从大到小检查空段，两端计数都保留 `$uint_bits(W)` 位。全零时两端均为 W。不要把全零解释为第零路。
- [one_hot_encode](lib/counts/one_hot_encode.xum)：N 位输入，位置输出 `$uint_bits(N−1)` 位，最低位编号为 0。分区折叠时同时检查两侧是否都有置位。空字和多热时位置均为 0、无效；仅多热置冲突位。若需要同时命中时仍选出一路，用[低位优先选择](../../stage97/components/lib/trial/first_one.xum)或仲裁器，不用独热编码替代。反向译码已有 [std.coding.one_hot_decode](../../../stdlib/std/one_hot_decode.xum)。

## 与固定 64 位树的差别

[逐项记录](results.jsonl)中 `fixed` 为[第 97 阶段试用库](../../stage97/components/lib/trial/coding.xum)，`generated` 为本次按宽度生成的实现。下表是整个监测器经 Yosys `synth -flatten -noabc` 后的组合单元数 / 最长组合级数。每个单独组件的 SV 代价见 `component_sv`。各值不能相加，组合后可能共享逻辑。

| W | 旧 SV | 新 SV | 旧门级 RTLIL | 新门级 RTLIL |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 2/2 | 2/2 | 2/2 | 2/2 |
| 5 | 80/19 | 55/7 | 97/19 | 57/8 |
| 8 | 116/19 | 74/11 | 132/19 | 74/7 |
| 17 | 260/22 | 250/16 | 281/22 | 231/19 |
| 64 | 698/26 | 698/26 | 684/22 | 684/22 |
| 65 | 拒绝 | 1040/29 | 拒绝 | 909/34 |
| 129 | 拒绝 | 2124/37 | 拒绝 | 1808/43 |

8 位时，单独的 `zero_count` 从 72/19 降至 30/7，另两项各自的 SV 代价不变。64 位时三项各自和组合代价都与旧版持平。**从 64 位扩到 65 位时要重新估算硬件。** `zero_count` 多出一次两端 64 位区间判断和条件移动，单独 SV 从 254/22 增至 509/29。旧三个组件在 65、129 位均报 `E_CONSTRAINT`。首版生成树在 64 位上代价偏高，改为按折叠层归并冲突，并将全零与非零时的首尾位置分开处理；中途曾误用保留字 `both`，已改为 `paired`。

## 验证和取舍

- 7 档共 9,116 组，含 7,609 组部分或全部未知。1、5、8 位穷举 0、1、X，其余宽度检查零字、满字、逐位单热点及多热、确定种子的随机字、逐位未知。旧组件另用相同的前五档 7,566 组。解释器用[复位前寄存器](cold.xum)注入 X，双 RTL 和两级 RTLIL 分别在综合前后驱动输入。
- 按每个输入的所有二态补全逐位求共识。没有观察到错误确定位；`single`、`multiple` 和 `parity` 在全部路径完全一致。计数和编号可能保守为 X，`conservative_bits` 记录各路径损失的可确定位数。8 位解释器中前导零损失从 6,550 位降至 543 位；置位计数仍损失 8,418 位。这些数字统计的是输出位，不是错误输入数。
- [5 位注错](faults.py)中，置位数恒零和首尾接反均在输入 1 时检出；误把任意非零当独热在输入 3 时检出。三项恢复后各通过全部 32 个二态输入。省去试用根报 `E_IMPORT`。
- 三项均可在本场景试用，未分别完成独立保留工程和 AI 修改，不作正式收录。没有用组合级数推断器件频率。

从仓库根复测。实测为 `b9e43c1a` 的默认 release、Python 3.14.4、Icarus 12.0、Yosys 0.52，外部工具需在 PATH。

```sh
python3 -m experiments.stage110.bits target/release/xumi > target/stage110-bits.jsonl
python3 -m experiments.stage110.bits.faults target/release/xumi
python3 -m experiments.stage110.bits.rewire target/release/xumi
```
