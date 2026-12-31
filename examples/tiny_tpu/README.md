# 4×4 矩阵乘法

从仓库根运行。默认顶层是 [TinyTpu](TinyTpu.xum)，`--matrix` 另测单个 PE、横向激活传递和纵向部分和传递。

```sh
xumi project examples/tiny_tpu/xumi.toml --matrix --events
xumi project examples/tiny_tpu/xumi.toml --events --emit sv > TinyTpu.sv
```

[输入和逐沿预期](matrix.jsonl)采用行优先顺序，左上角元素在最低位。A、B 的每项是 8 位有符号数，C 的每项是 32 位有符号数。

```text
 A                 B                 C = A × B
 1  2  3  4        2 -2  0  3        1  13  3 -3
-1  0  1  2        0  4  2  1       -1   5 -1 -7
 5 -2  3  1       -3  1  1  0        3 -14 -2 11
 2 -3  1 -1        2  1 -1 -2       -1 -16 -4  5
```

空闲时拉高 `start` 一拍。将采样输入的上升沿记为第 0 拍。[控制器](Controller4.xum)用 4 拍装载权重、7 拍错开各行输入、3 拍排空。[阵列](Array4.xum)的激活值向右走，部分和向下走。忙时再次拉高 `start` 会覆盖输入缓冲，不会重启控制器。

**在 `done` 拉高后的下一个上升沿更新完毕再读取完整结果。** 第 14 拍 `done=1`，右下角仍为 0；第 15 拍该项变为 5。最后一个事件在时钟保持高电平时拉低 `rst_n`，检查异步清零。

参考 [tiny-tpu 的 4×4 实现](https://github.com/tinycomputers/tiny-tpu/tree/910063ac2019e1ac8646d64ad176afd2c22a5d91/rtl)，保留[上游 MIT 许可](LICENSE.tiny-tpu)。
