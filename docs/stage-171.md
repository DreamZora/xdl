# 第 171 阶段：同一份 SystemVerilog，下游按实例改参

两路采样需要不同宽度、深度和标志位置，只导出一次。接收方不必安装 Xumi，两个实例也不需要两套模块名。

```sh
out=$(mktemp -d)
target/release/xumi export experiments/hdl_history/Trial.xum --format sv --parametric \
    --example experiments/stage171/history_tb.sv --out "$out/history"
cd "$out/history"
sha256sum -c SHA256SUMS
iverilog -g2012 -s tb -o ../sim design.sv example.sv
vvp ../sim
```

[下游测试台](../experiments/stage171/history_tb.sv)把 13 位数据放在标志上面，等三次采样；同时把 65 位数据放在标志下面，等两次采样。停采保持状态，清空即使在停采时也有效。看到 `PASS: 13-bit and 65-bit histories` 表示两个实例均交付了预期帧。

## 哪些东西能改

**只覆盖 `params.json` 中 `parameters` 列出的公开参数。** 例如 `Trial #(.W(13), .EXTRA(2), .TAG_MSB(1'b0))` 需要 13 位输入和 14 位输出。`manifest.json` 标明 `signature_scope: "default"`，不能用默认接口接入别的配置。端口错宽和同宽错接都须由接收方另行核对。

- `pos` 传正整数，`nat` 允许零，`bool` 传 0 或 1。`derived` 是不可覆盖的本地常量。`where` 和 `requirements` 是必须满足的条件；`verified` 来自显式 `@verified`，未覆盖配置在仿真中提示 `N_UNVERIFIED_PARAMS`，不影响综合。未声明样本时这张表为空。
- 保留完整实参再检查。例如分频灯中 `CLK_HZ` 可以传 `65'h1_00000000_00000004`。不要预先赋给 `int`、过窄向量，或用已经溢出的 SV 表达式来传参。模块能检查收到的值，不能恢复调用方丢弃的信息。
- 违反约束会启用一个特意未定义的模块，如 `XUMI_INVALID_EXACT_DIVISION_L4_C25`，定位到 [Blink 第 4 行](../examples/blink/compare/Blink.xum#L4)的整除运算。用 Icarus 展开实际接收端，Yosys 在读入后执行 `hierarchy -check -top 接收端顶层`；不要允许这些名字成为黑盒。多个条件同时失败时工具可能先报告不同位置。
- `map.json` 为 `xumi-parametric-map-v1`，每个 `sv_line` 对应原文件的 `at` 行列。端口、状态和常量保留 Xumi 名字；若和 SV 保留字重名，请按导出代码使用带尾空格的转义标识符。生成的内部量用 `xumi$size`、`xumi$index` 等前缀区分。行号不参与命名。
- 不传 `--parametric` 仍为[固定配置](stage-170.md)。`--parametric` 只接受 SV，不能和 `-P`、`--require` 一起使用。变更 Xumi 公式、接口或时钟后重新导出；接收方另有物理约束或检查器时按实际配置重新绑定。生产方用原命令加 `--check` 核对包，输出文件放在包外。

## 怎样避免默认配置掩盖问题

[导出器](../src/rtl/parametric.rs)从同一份已检查的输入快照读取尚未展开的语法树。默认额外级数为零，[移位循环](../experiments/hdl_history/Trial.xum#L13)在具体硬件 IR 中已经消失；重新打印该 IR 无法让下游加深历史。符号导出保留这个循环，还要检查两条静态分支。即使默认不选用的分支含有不支持的算子，也会在导出时定位并拒绝。

- [常量](../src/rtl/parametric/natural.rs)保留整除、向上或向下取整、`$uint_bits` 及自然数加减乘。SV 参数不预先指定整数类型；加法留进位，乘法留两侧位宽之和。下溢、零除、余数和硬件常量溢出分别检查。先验证数值再用于端口、状态范围或循环，避免接收方先截位后把错误配置当作有效。静态计算不生成硬件除法器。
- [硬件](../src/rtl/parametric/hardware.rs)限一个组合块或单沿同步块，支持 `bit`、`uint`、一维打包数组及其静态访问、拼接、选择、比较、位逻辑、回绕加减与留进位加法。数组第零项在最低位。范围以 `limits` 为准：SV 单词尺寸用正的有符号 32 位下标范围，打包数组最多 1,048,576 位，收集最多 65,536 项。实际工具容量可能更低。
- [静态生成](../src/rtl/parametric/family.rs)支持两臂定义同一目标、同一符号类型的单条 `let`。一维 `array_collect` 可先给从零连续排列的固定项，再用一个循环连续生成余项。下标为循环坐标或该坐标加固定前缀长度。检查项数、读取范围和元素位宽，空循环不要求不存在的元素合法。
- 子实例、具名记录、类型形参、函数、带符号数、存储、异步复位、多时钟、时序约束及设计内验证等超出此版本的参数化范围。遇到 `E_PARAMETRIC` 请按源码位置选择具体配置重新导出，不要删除检查或复位逻辑来通过。普通编译和仿真不受该子集限制。

## 验收

[独立合同](../experiments/stage171/contract.md)随 `5d2a948f` 先行登记。实现 `0389394f`、命令 `a08f9965`，随后 `4ead3aeb` 修复了名为 `true` 的布尔参数在静态分支中被误当成字面量的反例。默认取假时本应选第二路，旧输出却固定选第一路；修复后两个实例分别输出 17 与 5，只有未覆盖的那一路提示。

### 同一批参数与独立预期

用 `4ead3aeb` 解包后的普通版和静态 LLVM ORC 版分别在无 Python、无仓库环境中生成。接收端不提供 Xumi、Python 或原工程。在 Icarus 12 和 Yosys 0.52 上，[13 档记录](../experiments/stage171/results.json)共 2,259 拍、4,505 个沿前或沿后观察点。两种原生引擎、四种具体输出和下游改参均符合独立预期。综合前后逐档核对，参数化 SV 与具体 SV 的触发器位数、组合单元和最长逻辑级数逐档相同。

| 接收端实际变更 | 结果 |
| --- | --- |
| 采样历史 `base / mix / wide / edge`，另取 7 位五级和 17 位四级 | 分别为 9、42、132、2、40、72 位状态。单独把 `mix` 和 `wide` 放进同一个顶层，共 174 位状态，另验 513 个观察点 |
| 分频半周期 1、3、8、12,500,000 和 4,611,686,018,427,387,905 拍 | 含 LED 共 2、3、4、25、64 位状态。每档 129 拍；最长两档只验短程不翻转与实际位宽，不能据此断言已跑完一个周期 |
| [帧宽](../experiments/stage171/framed.xum) 8 → 16 位 | 合法未覆盖，实例化只发提示。再加一位则违反 `where`，Icarus 和 Yosys 均定位到第 5 行第 3 列 |

10 个非法覆盖均被 Xumi、Icarus 与 Yosys 拒绝，包括三个低 64 位看似合法的实参、非法宽度和整除、强制覆盖派生量 `FRAME`。合法但接错时不是参数错误：`mix` 反转标志位置，第 4 拍沿后应为 1，实际 8192；停采时遗漏清空，第 5 拍沿后应为 0，实际 1。恢复正确接线后通过。

运行 `cargo test --locked --test parametric_sv --test rtl_export`，再按[接收方复测](../experiments/stage171/README.md#逐档复测)用普通版和静态 ORC 版交叉验证。专门区分未测但合法、实参值错误、派生量误覆盖和本次无法参数化的设计。
