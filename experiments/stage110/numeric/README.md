# 第 110 阶段：补码边界和三种计数规则

同一位型按无符号和补码解读，**进借位、补码溢出与舍入后越界是三件事**。这组例子在输出端分别暴露它们，便于逐项检查。

## 组合逻辑的选择

| 需求 | 实现与决定 | 可复现的边界 |
| --- | --- | --- |
| 饱和加法 | [balance](balance.xum) 调用 [add_carry](../../stage97/components/lib/trial/add_carry.xum)。同时需要进位、溢出和两种饱和结果时保留试用；只求和优先用 `+%` 或 `+&` | 3 位的 0 + 3 + 1 无无符号进位，但有补码溢出。无符号结果是 4，补码上限是 3 |
| 饱和减法 | 同一调用方的 [sub_borrow](../../stage97/components/lib/trial/sub_borrow.xum) 复用加法器，计算 a − b − extra。保留试用 | 3 位的 0 − 0 − 1 有借位而无补码溢出，饱和值分别为 0 和 7（补码 −1） |
| 绝对值 | [magnitude](../../stage97/components/lib/trial/magnitude.xum) 返回 W 位**无符号**幅值。保留试用；不要当有符号饱和绝对值 | 3 位补码最小值 −4 的幅值为 4，仍用 3 位补码解读会重新变成 −4 |
| 比较 | [signed_order](../../stage97/components/lib/trial/signed_order.xum) 同时比较并给出最小和最大值；位串接口保留此写法 | 把补码比较改成 `a < b` 时，3 位的 0 与 4（−4）在第 9 组首次读错 |
| 取偶与截限 | [Quantize](../../stage95/signed/Quantize.xum) 先用正式库 [round_even](../../../stdlib/std/round_even.xum) 保留舍入进位，再由 [narrow](../../../stdlib/std/narrow.xum) 饱和。不另建组合接口 | 10 位输入 508，右移 3 位得到 63.5，取偶为 64，7 位补码结果应限到 63。若只取低位，第 509 组返回 64（−64） |

[之前的单项替换](../../../docs/stage-97-components-arithmetic.md)已经对照直接表达式与试用组件。本次用相同的 a、b 与额外输入同时校验两种解读，不将整个 `balance` 的单元数算给某一组件。两条组合通路均无状态、不引入时钟。

## 计数到达端点后怎样处理

- **只递增、循环使用**：试用 [modulo](../../stage97/components/lib/trial/modulo.xum)，启用且到达 N−1 时返回 0。
- **双向、禁止越界**：试用 [bounded_counter](../../stage97/components/lib/trial/bounded_counter.xum)，上限 LIMIT 和 0 处饱和。若请求被阻塞需要单独通知，不能只读取这个计数。
- **双向、两端循环**：用普通 Xumi 的 [reversible](reversible.xum)。N 为正整数，状态与输出为 `$uint_bits(N - 1)` 位，N=1 时位置恒为 0，单方向请求仍表示越界。该例保留在工程中，未独立通过跨领域迁移与修改验收。

三者均在上升沿同步高复位，优先于清零和本次操作。双向计数的 up 和 down 同时为 1 时抵消，即便正好处在边界。启用清零时不计越界。模计数的 wrap 与双向循环的 crossing 都是**沿前组合条件**，复位期间不消费，不能当作下一拍的事件或时钟。初稿用复位口直接屏蔽 crossing 被 `E_RESET` 拒绝，现与模计数器保持相同的采样约定。

从仓库根用开发版运行，下例的最后一拍从 0 向下回绕。观察 `before.crossing=1` 与 `after.index=4`。

```sh
d=experiments/stage110/numeric
target/release/xumi "$d/reversible.xum" -P N=5 --sim - <<'END'
{"inputs":{"rst":1,"clear":0,"up":0,"down":0}}
{"inputs":{"rst":0,"clear":0,"up":0,"down":1}}
END
target/release/xumi "$d/balance.xum" --library-root experiments/stage97/components/lib --emit sv
```

## 实测与复跑

基线 `b9e43c1a`，Icarus 12.0、Yosys 0.52。用[独立整数、精确分数和状态参考](__main__.py)检查 26 档、10,590 组输入。每档均对照解释器、Verilog、SystemVerilog、字级和门级 RTLIL 的综合前后结果；计数核对首个复位沿之后的状态及后续各沿的前后输出。另查 4 项非法参数拒绝、11 项可编译故障的解释首差及恢复。最初用等输入宽度的算术右移代替舍入时被端口类型拒绝，改为相同输出宽度后才计作行为反例。

- 加减和比较：1、3、5 位穷举，17、65、129 位测极值及邻值共 2,670 组。
- 取偶再限幅：2、5、6、10 位穷举，34、129 位测正负半值及上下限共 1,188 组。
- 循环位置数 N=1、2、5、8、17，双向循环 3,856 拍，单向 964 拍。LIMIT=1、4、7、16 的饱和计数 1,912 拍。双向循环从每个位置尝试全部 16 种复位、清零、加减组合。

[原始记录](results.json)列出所有参数及故障。表中为 `synth -flatten -noabc` 后的触发器位数 / 组合单元数 / 最长组合级数，不能当作布线时钟频率。

| 工程 | SV、Verilog 与字级 | 门级 |
| --- | ---: | ---: |
| balance，W=3 | 0 / 80 / 10 | 0 / 61 / 8 |
| balance，W=129 | 0 / 3938 / 28 | 0 / 2455 / 134 |
| Quantize，W=10、F=3、N=7 | 0 / 37 / 8 | 0 / 36 / 10 |
| modulo，N=5 | 3 / 15 / 4 | 3 / 15 / 5 |
| bounded_counter，LIMIT=4 | 3 / 23 / 8 | 3 / 24 / 6 |
| reversible，N=5 | 3 / 35 / 6 | 3 / 34 / 7 |

三种计数行为不同，不能因单向模计数面积较小就替代双向循环。129 位加减例中，门级输出组合单元较少，组合级数却明显增加。采用前应在目标器件上复查关键路径。本轮为已知输入的数字行为和通用综合对照。

```sh
python3 -m experiments.stage110.numeric target/release/xumi > target/stage110-numeric.json
cmp target/stage110-numeric.json experiments/stage110/numeric/results.json
```
