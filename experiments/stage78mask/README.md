# F47　掩码覆盖与未知值

[旧文件](before/XMaskMerge.xum)来自 `ef9672ee`，仅用来复核历史证据。用同一静态 RC1 程序运行[最小复现](../stage78lang/Masked.xum)，分别给包内和当前库根。首事件旧值 X，写入 1，掩码 1。旧实现的合并值为 X，应为 1。变化标志无法确定，仍为 X。

```sh
kit=target/deliver/rc/dist/kit
for root in "$kit/stdlib" stdlib; do
    "$kit/xdl" experiments/stage78lang/Masked.xdl --library-root "$root" --events experiments/stage78lang/one.jsonl
done
```

验收以独立逐位选择为准。已知掩码严格取对应输入，旧位和新位相同且已知时，即使掩码未知也必须保留。变化标志按可行的旧值、新值和掩码的所有二态取值判断。穷举三输入各取 0、1、X 的组合。再用 13 的双引擎和四输出综合前后复测已知激励、最早错误和资源，保留 22 的真实调用。未知态的综合前验证与综合后实测分别记录。

## 结果与复核

```sh
python3 -m experiments.stage78mask --compiler target/deliver/rc/dist/kit/xdl > target/mask.json
cmp target/mask.json experiments/stage78mask/results.json
python3 -m unittest discover -s experiments/stage78mask -t .
```

[记录](results.json)按 prior、replacement、mask 输入及 merged、changed 输出排序。解释器从未复位的[寄存器](Unknown.xum)取得 X，双 RTL 和经 Yosys 0.52 转写的两级 RTLIL 直接驱动 0、1、X。每种输出分别在通用综合前后用 Icarus 12.0 重放。逐种枚举所有可能的二态补全，每个输出只有在所有补全一致时才判为已知。旧版九路均只在 `x01`、`x11` 错误。修正后九路各 27 组一致，包括未知掩码两侧都为 1 的情形。ORC 仅用于下文的已知输入。

合并改用按位选择。保留旧值的条件为掩码清零或新位为 1，写入的 1 另由新值与掩码提供。这样两侧同为 1 时不依赖掩码，变化标志仍由选中位差异决定。无需改变硬件 IR 或引入特殊库语义。

[13 复测](after13.json)用原静态程序及同版 ORC 加修正库。25 组正例共 5,709 拍或事件，7 个故障、12 个拒绝、256 次硬件回放。ORC 19 组正例通过、5 个故障检出，8 项按原限制拒绝。W 为 1、3、8、65 时，四格式的 `synth -flatten -noabc` 组合单元均从 4W−1 增至 8W−1，寄存器为零。[22 的调用者](after22.json)中 8 位 MaskedPick 同样增加 32 个组合单元，深度增加一级。未测目标 LUT 或时序。保持试用，80 再评估资源取舍。
