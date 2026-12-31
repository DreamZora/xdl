# 第 105 阶段：定长二维视图

以普通 Xumi 表达紧排的定长向量，不跨模块共享声明。行优先，坐标 `(r,c)` 的第 `b` 位来自 `words[(r*C+c)*W+b]`。这个下标是数学记号，源码中静态读写用 `slice` 与 `cat`。R、C、W 都是正整数；R=1 即一个定长向量。所有模块均为组合电路，无额外状态、背压或周期。

- [pick_2d](pick_2d.xum) 先按行选整条，再按列选字。分别用最小无符号位宽编码行和列（至少一位），任一维越界时 `valid=0, value=0`，有效零为 `valid=1, value=0`。禁止仅按 `r*C+c` 判断越界：例如 C=5 的 (0,5) 不得读出 (1,0)。对照[静态枚举](explicit/pick_2d.xum)和[两个动态位段](range/pick_2d.xum)。
- [transpose](transpose.xum) 将每个字重排到 `columns[(c*R+r)*W+b]`，字内位序不变。只需要重排时无需实例化选择器。运行时选列或归约时，可按 R 个字为一组继续处理。
- 在父模块内用 `inst cell = pick_2d[R = R, C = C, W = W](words = words, row = row, col = col)`，接 `cell.value` 与 `cell.valid`。命令行显式加 `--lib experiments/stage105/pick_2d.xum --library-root stdlib`。只用转置时只需 `--lib experiments/stage105/transpose.xum`。

从仓库根直接试用。下例 2×3 个二位字，低地址起依次是 0、1、2、3、0、0。输入沿用字的十进制位型：

```sh
target/release/xumi experiments/stage105/pick_2d.xum --library-root stdlib \
  -P R=2 -P C=3 -P W=2 --sim - <<'JSON'
{"inputs":{"words":228,"row":1,"col":0},"expect":{"value":3,"valid":1}}
{"inputs":{"words":228,"row":0,"col":3},"expect":{"value":0,"valid":0}}
{"inputs":{"words":228,"row":0,"col":0},"expect":{"value":0,"valid":1}}
JSON
```

## 调用和复测

[图像列和](profiles.xum)把每个像素列交给[平衡加法树](../stage96/sum_tree.xum)，另读一个动态坐标。第零列的精确和从 `sums` 的最低位开始，每列 `W + $uint_bits(R - 1)` 位。[中断按优先级重排](interrupts.xum)把按设备紧排的请求按优先级分组，只有确认有效的在位请求才输出清除使能。两者都无状态，未加入时钟、寄存或隐式流水。

```sh
s=experiments/stage105
target/release/xumi "$s/profiles.xum" --library-root stdlib \
  --lib "$s/pick_2d.xum" --lib "$s/transpose.xum" --lib experiments/stage96/sum_tree.xum --emit sv
target/release/xumi "$s/interrupts.xum" --library-root stdlib \
  --lib "$s/pick_2d.xum" --lib "$s/transpose.xum" --emit netmap
```

`N_UNVERIFIED_PARAMS` 标出下层组件尚未声明的参数覆盖，不阻止合法例化。两组测试均从仓库根运行，需默认 release、Python 3.11+、Yosys 和 Icarus。

```sh
python3 -m experiments.stage105 --compiler target/release/xumi > target/layout.json
python3 -m experiments.stage105.unknown --compiler target/release/xumi > target/partial.json
```

[二态结果](results.json)中每档分别记录输入数、各写法共享特化的 IR 节点总数、定义数、展开后的子实例数以及四格式的 `[组合单元数, 最长链级数]`。`pins` 由 IR 切片和 `netmap` 取得，记录各坐标在两端的低位和四份输出中的信号声明行。另见[四态判据](unknown/README.md)和[采用决定](../../docs/stage-105.md)。
