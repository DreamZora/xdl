# 通信误码：校验位、分段 CRC 与短字纠错

需要知道一条线上是否发生奇数次翻转时，给字附一个偶校验位。计算帧校验值时，每次保留原始 CRC 余数，尾字只计有效位。短字需要纠正一次翻转时，使用扩展汉明码，接收端必须检查错误标志。

[试用库 `trial.integrity`](lib/trial/integrity.xum) 只用普通 Xumi。四个模块都为零拍组合逻辑，无时钟、状态和副作用。调用者负责采样、复位、握手和错误处理。示例从仓库根执行：

```sh
d=experiments/stage110/integrity
target/release/xumi "$d/frame_byte.xum" --library-root "$d/lib" --emit sv
```

## 选择组件

- [`parity`](lib/trial/parity.xum) 对 W 位 `data_in` 生成两个可选的附加位。附上 `even` 后总置位数为偶数，附上 `odd` 后为奇数。只查偶校验的接收端把**整个收到的码字**接入，`even=1` 表示错误。偶数次翻转可能漏掉；例如从 0 翻转最低两位。按 W 个叶子生成异或树，W 为任意正整数，替代[固定 64 位归约树](../../stage97/components/lib/trial/reduce.xum)的校验位分支。试用保留：小定宽字可直接异或，通用版还需独立迁移。
- [`crc_chunk`](lib/trial/crc_chunk.xum) 输入 W 位原始余数 `residue`、W 位多项式 `poly`、N 位 `data_in` 和 `$uint_bits(N)` 位的 `count`。W、N 均为正整数。省略多项式最高次项；ORDER=1 使用正常系数、先读最高位，ORDER=2 使用反转系数、先读最低位。只处理前 count 位，0 位直通，越界时 `valid=0` 且 `result=residue`。有效标志只指长度合法，不检查多项式、不代表帧正确。初值、最终异或和校验比对归协议。试用保留：能按协议固定的引脚建议接常量，运行时配置会增加逻辑。
- [`secded_encode`](lib/trial/secded_encode.xum) 把四位 `data_in` 编为八位 `word`，从低位到高位依次为 p1、p2、d0、p4、d1、d2、d3、总偶校验。[`secded_decode`](lib/trial/secded_decode.xum) 检查八位 `received`，合法时直接给出四位 `data_out`，两个标志均为 0。单错含校验位错误，`corrected=1` 且载荷正确；双错时 `uncorrectable=1` 并屏蔽载荷为零。两项留在试用库，固定字长和位序必须与通信双方约定一致。

三错以上不能依靠这两个标志判定原数据是否恢复。比如原字为零，[链路](link.xum)翻转 `0x07` 后译码器报告已纠正，实际输出 1；翻转 `0x87` 正好变为载荷 1 的另一个合法码字，两标志均不置位。两种模式都保留在回放中。

## 实测与代价

[逐项数据](results.json)以 Yosys 0.52 的 `synth -flatten -noabc` 后通用单比特组合单元数和最长组合级数计。表中范围是四种输出的差异，全部没有触发器；组合级数不代表器件频率。

| 检查对象 | 组合单元 / 级数 | 独立预期与用途 |
| --- | ---: | --- |
| 奇偶树 8 / 129 位 | 8 / 4、129 / 9 | 1、7、8 位穷举，65、129 位查全零、全一和每个单热点，用置位数判定 |
| 可编程 CRC，W=8、N=8 | 239～253 / 33 | 两个方向以整段多项式长除为参考，改变初值、多项式、数据和长度；另有 W/N 为 1/1、3/3、16/13、65/5，前两档穷举 |
| [固定 CRC-32](frame_byte.xum) 与[手工展开](../../../examples/mac_frames/CrcByte.xum) | 均为 112 / 7 | 初值三种，逐字节与 Python `zlib.crc32` 对照，先后转换原始余数与外部结果，各 795 组 |
| [13 位整段与 8+5 分段](fragments.xum) | 整个对照顶层 39 / 8 | 查前缀余数及最终两份结果。三种初值、15 种有效载荷与全部 8 种尾部填充，共 360 组 |
| SECDED 编码、译码、[注错链路](link.xum) | 7 / 2、41 / 8、63 / 11 | [独立码表](ecc.py)与最近码字判据。每个原码字遍历 256 个翻转掩码：16 无错、128 单错、448 双错、3,504 超保证。接收端只有 256 种不同输入 |

21 档合计 15,510 组观测，包含对照实现和重复收到的码字。解释器首次请求与热重放的实际轨迹、四种硬件输出和来源映射一致；单独用 Icarus 12.0 核对每份输出综合前后行为。ORC 另验 15,379 组，129 位的 131 组因超出 128 位入口范围报 `E_TARGET`，不计为 ORC 通过。缺库、W=0、非法 ORDER 分别要求 `E_IMPORT`、`E_PARAM`、`E_CONSTRAINT`。所列测试使用已知输入，不保证综合前后未知位传播等同。

## 从仓库根复测

留存数据使用开发基线 `b9e43c1a` 的默认 release 程序（`target/iteration-base`）和已有的 LLVM ORC debug 程序（`target/constant_math/orc/debug/xumi`）。需要 Python 3.11+、Icarus、Yosys；可选引擎另需 LLVM 21。不测 ORC 时去掉第二行和 `--jit` 参数。

```sh
cargo build --locked --release --bin xumi
cargo build --locked --features llvm-orc --bin xumi
python3 -m experiments.stage110.integrity target/release/xumi --jit target/debug/xumi
```
