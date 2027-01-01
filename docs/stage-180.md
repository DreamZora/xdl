# 第 180 阶段：让参数和检查器一起交给 SV 接收方

同一条两级通路接 8 位和 129 位两种数据，[接收方](../experiments/stage180/relay_tb.sv)可以在一个 SV 文件里同时例化两档，独立保留两份状态和采样历史。导出端只需一次编译：

```sh
d=experiments/stage180
out=$(mktemp -d)
xumi export "$d/relay.xum" --lib "$d/delay_word.xum" --format sv --parametric \
    --require pipeline --example "$d/relay_tb.sv" --out "$out/ip"
cd "$out/ip"
sha256sum -c SHA256SUMS
iverilog -g2012 -s tb -o ../sim design.sv checks.sv example.sv
vvp ../sim
```

预期输出 `PASS two instances`。129 位档不在声明的验证样本内，应提示一次 `N_UNVERIFIED_PARAMS`。只有仿真用到 `checks.sv` 和 `example.sv`，综合使用 `manifest.json` 的 `compile_order`。

## 按实际实例核对端口

[顶层](../experiments/stage180/relay.xum)的 `W` 分别取 6 和 127。两次调用都把 `W + 1` 传给[子模块](../experiments/stage180/delay_word.xum)的 `BITS`，子模块再用 `SIZE = BITS + 1` 确定数据宽度。两个调用即使用不同表达式计算同一值，也保留各自的接线和状态。覆盖 `W` 时按实际的 `W + 2` 位连接顶层；清单里的 `signature_scope: "default"` 只描述默认实例。

- **从调用查声明。** 层次包中的 `params.json` 为 `xumi-parameters-v2`。`definitions` 按依赖顺序列出每个模块一次。`modules.relay.instances.second` 记录目标、显式参数、输入表达式和调用位置；`modules.delay_word` 给出参数默认表达式、派生尺寸、端口类型和约束。显式实参在父模块里求值，省略的默认值和私有尺寸只在子模块里求值。
- **从错误查原行。** `map.json` 为 `xumi-parametric-map-v2`。`lines` 里的 `sv_line` 从整个 `design.sv` 第一行起算；用 `module`、`source`、`at` 返回原行列。子实例输出如 `first.q` 变成 `first$q`，实例名是 `xumi` 时用 `xumi$pin$q` 避免与检查器或内部常量重名。
- **拒绝无声截断。** 覆盖 `IN_W=9` 或 `OUT_W=7` 仍能生成普通 SV 接线，但与默认两级寄存器宽度不符。`XUMI_INVALID_CONNECTION_…` 在父级定位。覆盖 `W=128` 违反子模块的 `where`，由子级 `XUMI_INVALID_WHERE_…` 定位。对照相应模块的 `requirements`，修正参数后重新展开。Yosys 须执行 `hierarchy -check -top 接收端顶层`，不能补上同名空模块或允许黑盒。
- **接收端仍负责自己的接线。** 传入完整的 SV 整数常量，不要先经过会溢出或截断的表达式。包内检查无法复原接收方已丢掉的位，也无法发现同宽错接。接收端应有独立引脚预期。

## 断言和设计用同一份实参

`--require pipeline` 要求交付顶层断言。接收端用与 DUT 相同的参数例化 `XumiCheck_pipeline`，全部同名引脚接实际 DUT 的输入输出。它只观察，不另建 DUT。先给一个有效同步复位沿，随后在每次上升沿**之前**采样：

- `xumi_hit` 表示满足触发条件且历史足够；同拍断言此时也会置 `xumi_checked`。若 `xumi_failed` 为 1，保存本拍输入、输出及此前历史。判定数为零是未触发，不算通过。引脚含未知位时改用原生检查，不能把 X 当成零。
- `when` 只限定触发。禁用采样时冻结历史，取消或复位时清空。`past` 取前 1～4096 次有效采样，`stable` 比较前一次。示例中两拍历史使首个有效检查发生在复位释放后的第三个上升沿前。
- `manifest.json` 的 `verification.rules` 给出声明位置、导出模块及在 `checks.sv` 的首末行，或不能导出的原因。只支持顶层单上升沿、同步复位、沿前、二态端口的同拍断言。内部信号、子级规则、沿后断言、假设、覆盖、响应窗口留给原生验证。缺少必需规则或不能导出就拒绝交付；`execution: "not_run"` 表示导出器未执行下游测试。

## 固定拓扑的边界

层次导出延续[单模块子集](stage-171.md)，每个模块一个组合或单沿同步块，跨层用具名控制引脚、`bit` 和 `uint`。子实例必须直接声明，不能按参数增删。局部静态分支或循环可能改变组合依赖时，当前模块及其调用者必须先连接实例再读取其输出，防止默认配置无环而改参后形成组合环。

不支持的构造按源码位置报 `E_PARAMETRIC`。需要类型参数、存储、多时钟、显式时序约束、按参数改变实例图或在命令行用 `-P` 时，按每档实际配置使用[固定导出](stage-170.md)。固定导出仍生成 `checks.v`；单模块可改参包的参数和映射仍为 v1。生产端在原命令后加 `--check` 核对整个目录，新一份交付使用新目录。

## 复验

[公开判据](../experiments/stage180/plan.md)在 `541ae02f` 预登记。[隔离复测](../experiments/stage180/README.md#复验)核对三档、两档并存、旁路故障、未触发、错误参数、错件恢复和关闭检查时的硬件。旁路故障在第 2 拍沿后就应由独立预期检出，断言须到第 4 拍沿前才有足够历史。这两项不能互相代替。

```sh
cargo test --locked --test rtl_export --test parametric_sv --test parametric_hierarchy --test parametric_checks
python3 -B -m experiments.stage180 --compiler "$x" --jit "$jit" --out "$RUNNER_TEMP/stage180"
```
