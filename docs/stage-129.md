# 第 129 阶段　用实际综合检查修改预算

把 8 位 RAM 从 3 项加深到 5 项，存储容量 40 位刚好符合要求，综合却超了两项预算：48 位触发器超过 40 位，最长组合链增加 3 级，超过允许的 2 级。改成 4 项时，40 位触发器正好达标，组合链从 5 级降到 4 级。

```sh
xumi=target/release/xumi
yosys=$(command -v yosys)
ram=examples/storage/ram.xum
"$xumi" diff "$ram" "$ram" --synth sv --yosys "$yosys" \
    --budget experiments/stage129/ram.toml --old -P D=3 --new -P D=5
```

这次命令应退出 2。把最后的 `D=5` 改为 `D=4` 即可恢复到 0。加 `--json` 时沿用 [xumi-diff-v1](stage-113.md)，`changed` 仍表示结构变化，新增的 `synthesis` 含 `old`、`new`、`comparison`、`status` 及所选的 `budget`。两侧使用各自已展开的同一份设计，综合目标、工具与预算只给一次。不选综合或预算时不运行资源分析。

## 从单次盘点到基线

```sh
"$xumi" resources experiments/stage14/xumi.toml
"$xumi" "$ram" -P D=3 --emit netmap > target/ram3.map
"$xumi" resources "$ram" -P D=3 --verify-map target/ram3.map \
    --synth all --yosys "$yosys" > target/ram3.json
"$xumi" resources "$ram" -P D=5 --synth all --yosys "$yosys" \
    --compare target/ram3.json > target/ram5.json
"$xumi" resources "$ram" -P D=3 --synth all --yosys "$yosys" \
    --verify-report target/ram3.json
```

[原生入口](../src/commands/resources/mod.rs) 默认输出 JSON。可给顶层源码及 `diff` 的设计选项，也可单给工程清单，先由 `project` 核对锁与声明测试；显式时钟测试使用 `--events`。清单模式的资源来源使用绝对路径。工程键和顶层轨迹记录在 `inputs`，测量结束时重新核对输入。普通盘点和纯结构预算不需要外部工具，但要求四种硬件输出都能建立映射。

- `--verify-map` 对照当前完整的 `xumi-netmap-v1`。换参数、改写端口或提供仅含双 RTL 的映射时，返回 `E_STALE_MAP`。
- `--compare` 比较完整性核验通过的原生报告。同名顶层、编译器和 Yosys 身份、目标集、综合流程必须一致。差值按新减旧计算；`edits` 按实例路径与对象名列增删改，纯位置变化单列在 `moved`。根据源文件、实参、特化和镜像内容推算 `direct_paths` 以及包含上层的 `affected_paths`，不能当作实测缓存失效。
- `--verify-report` 重新执行并要求报告完全一致；若原报告用了比较或预算，复查时应提供相同的基线和规则。内容损坏或陈旧报 `E_STALE_REPORT`。原生格式为 `xumi-resources-v2`，增加了保层实测、结构指标和预算结果；[旧工具](stage-15-resources.md)的 v1 报告须用原始工程重新建立基线。摘要用于发现误配与损坏，基线须来自可信构建。

## 哪些是实测

`estimate` 累加每条实例路径上的声明，包括读结果寄存器及只读容量。用 `paths` 查特化，再由 `definitions` 查 `local`、`items` 与源码。逻辑操作数和组合段深度在 `metrics`。例如双域 Relay 共声明 104 位，两个复位释放链只在拥有它们的父层计 4 位。四种输出分别综合均为 102 位触发器。

`--synth sv|v|rtlil|gates|all` 必须显式传入 `--yosys PATH`。当前外部进程监督使用 Linux 和 procfs。各目标在独立临时目录中运行三个独立的 Yosys 进程，每步上限 120 秒。结果在 `generic.<目标>`，未执行项在 `generic_not_run`：

- `raw`：按实际 `$mem_v2` 核对存储名、形状和端口，并数 `$mul`。不一致列在 `bank_mismatches`；需要强制一致时给 `sv.raw.bank_mismatch_count` 设置上限 0。门级 RTLIL 已将数组展开，`expanded` 表示没有残留数组，不表示使用硬 RAM。
- `mapped`：`synth -flatten -noabc` 后检查结构、组合环及残余存储。触发器位、锁存位及组合单元合计为 `area_cells`；`comb_levels` 按驱动关系取最长组合链，每个组合单元一级，状态边界断开。通用单元个数不能换算为硅面积、LUT 占用或物理时延。
- `hierarchy`：另用 `synth -noabc` 保持层次。通过实际留下的实例查对应特化的本地单元与本地组合级数。子模块不重复计入父层；这些数字不可分摊展平后的共享逻辑，也不能将各层级数直接相加。

[三站发布电路](../experiments/stage113/hold/station/publish.xum)改接 `publish.y.reading` 后，声明和保层综合均为 1 + 3×5 = 16 位；展平时两个站点采到同一输入，合并后只剩 11 位触发器。另一个[地址选择器](../experiments/stage113/synth/address/equivalent.xum)多了一次异或零，结构操作数 2→3，但两版均为 12 个组合单元、5 级。资源下降不能证明功能正确，资源不变也不能证明等价。

## 将规则用于 CI

[预算表](../experiments/stage129/ram.toml)可重复写 `[[rule]]`，每条至少有 `max`、`max_delta` 之一。上限含等号。绝对值检查新设计，增量还需 `diff` 的旧侧或 `resources --compare` 基线。要限制某个实例本层实测的触发器位数，可用：

```toml
[[rule]]
metric = "sv.local.flops"
path = "publish.y"
max = 5
```

`estimate.*` 可选 `path`，`metrics.*` 属于整个设计。目标下的 `raw.*`、`mapped.*` 是全设计数值，`local.*` 必须指定实例路径。规则结果保留基线、实际值、增量、上限和状态。缺少测量、指标、路径或增量基线时值为 `null`，不按零处理。

| 退出码 | 判定 |
| --- | --- |
| 0 | `ok`：完成所选检查，无预算超限 |
| 1 | 输入、编译、映射或报告核验失败，诊断见标准错误 |
| 2 | `exceeded`：至少一项预算超限且所有项都有覆盖 |
| 3 | `tool_failed`：外部工具不可用、执行失败或产物无效 |
| 4 | `incomparable`：顶层、工具、目标或流程不一致，不给差值 |
| 5 | `uncovered`：至少一条规则缺少依据；其他超限项仍逐条保留 |

## 复测

从仓库根运行 `cargo test --locked --bin xumi --test resource_inventory --test resource_budget --test diff_cli --test diff_paths`。清单用例 Rig 检查 96 拍、两份约束、25 条路径和 190 位寄存器；轮询发送工程检查 35 拍与 70 位寄存器。

[独立验收](../experiments/stage129/README.md)在不含 Python 和仓库的断网环境运行同一程序及选定的 Yosys 0.52。七个配置的解释器、SV 和独立综合网表分别检查 2,248 组样本、2,443 个观察时刻。RAM 3→5 四种输出均多 16 位触发器，前三种多 43 个组合单元，门级多 48 个。另验超限与恢复、缺工具、不同目标、缺基线、旧映射和旧报告。
