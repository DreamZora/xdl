# 97　组合运算替换合同

公开对照。以直接表达式为基线，先单独替换每个计算，再整组替换。候选用同级 `lib` 下的显式 `trial.math`、`trial.product`、`trial.words`。旧实现见 `728c782b:experiments/stdlib/std`。不用任一 HDL 的输出作参考。

- 行地址：无符号行号和独立位宽的步长做全积，以基址和进位作加法，另算剩余容量和借位。按任意精度整数分别检查回绕、进借、饱和及同一批位型的补码溢出。改错操作数高位、借位极性和进位可直接检出。
- 滤波：对两个补码样本排序，检查选中来源及相等，较小值与独立宽度的系数做有符号全积。分别保留符号和无符号幅值，并固定移位。含最小负数和等宽移满，保留全积再决定缩放。反转排序或填充值、错符号和错输入应改变观察值。
- 非环形字段更新和字对齐：对同一控制字与完整距离并行检查固定上限移位、独立宽度移位、左右旋转、旧字段及更新值。移动过宽完全填充，非法旋转与越界写保持原字。按逐位坐标参考，不允许下标截断成合法值。部分未知距离另对照所有补全，区分保守未知与错误确定位。

窄配置穷举，另测非整字、跨 64 位和 128 位边界。普通解释执行，另查可选 ORC 边界。硬件对照选非二次幂配置，双 RTL、字级和门级 RTLIL 分别回放综合前与 Yosys `synth -flatten -noabc` 后，记录组合单元、级数与状态。对每项记录接线或表达式注错的首差，恢复后验明原始功能。旧实现的真实结构上限不作覆盖样本上限。公开题不计新保留工程或独立修改。

## 运行

[行地址](row_address.xum)、[滤波](filter_pair.xum)、[位段重排](field_patch.xum)直接导入小写试用组件。脚本从 Git 提取旧根 `728c782b` 和字段操作初版 `75e63bd0`，分别标记为 `legacy` 与 `initial`。`combined` 使用本目录配套的小写根。运行 128 位[窄中间量版本](narrow_path.xum)不需要库。普通编译只用第一或第二条命令。完整复查另需 Python 3.12+、Icarus 12.0、Yosys 0.52 和启用 LLVM 21 的 ORC 程序。

```sh
target/release/xumi experiments/stage97/components/arithmetic/field_patch.xum --library-root experiments/stage97/components/lib --emit sv
target/release/xumi experiments/stage97/components/arithmetic/narrow_path.xum --emit v
python3 -m experiments.stage97.components.arithmetic --compiler target/release/xumi \
    --orc target/stage92/finalorc/release/xumi > target/stage97-arithmetic.jsonl
cmp target/stage97-arithmetic.jsonl experiments/stage97/components/arithmetic/results.jsonl
```

[逐项结果](results.jsonl)每行是一个参数档次，各方案以同一独立整数和位坐标预期计分。三条 `rejection` 行是参数错误。末行的四态检查按各引脚的保守未知位数和首差分组，要求当前库的两个有效位均等于全部二态补全的共识，数据未出现错定。另查[最窄与超宽距离](cold_bounds.xum)。复测时工具版本和生成文本位置会影响首差位置或综合统计，应逐字段判断差异。
