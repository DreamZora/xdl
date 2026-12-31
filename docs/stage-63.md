# 63　同步复位到达时间

**默认构建自 `840d94e2` 接受顶层同步复位的显式到达窗口。** 在已有的 `timing` 块或外部 `.xumt` 中使用 `reset`，和普通输入一样给出外部信号相对参考沿的最早、最晚到达时间。约束不改变电路。预算约束线上的信号，复位极性和触发方式仍由硬件域声明决定。

## 试用

这是[完整约束](../examples/stage63/budgets.xumt)里的两条复位预算。也可以在顶层模块的域声明之前放同样的 `timing` 块。模块与工程文件中的时钟和预算一起解析。

```xumi
timing {
    clock tx_clk = 10ns
    clock rx_clk = 20ns
    reset tx_rst relative rising(tx_clk) min 100ps max 0.2ns
    reset rx_rst relative rising(rx_clk) min 0.1ns max 200ps
}
```

```sh
cargo build --release --locked --bin xumi
exe=target/release/xumi
top=examples/stage61/EventMeter.xum
lib=examples/stage61/Toggle.xum
t=examples/stage63
"$exe" "$top" --lib "$lib" --timing "$t/budgets.xumt" --emit timing
```

每个复位条目都有 `direction: input`、`reset: true`、`active_high`、`register_bits`、`clocked_memories` 和全部声明位置。例中每域 6 位寄存器，三位计数器、一位翻转寄存器、两级同步器。约束与硬件都可以改名，绑定用实际接线。报告中的 `1/10`、`1/5` 单位为 ns，源级检查仍为 `sta: not_run`。

- 时钟必须已声明，参考钟和沿必须与同步复位的使用域相同。允许上升沿、下降沿和两种复位极性，允许负时间，须满足 min ≤ max。仅有域声明而无寄存器和时钟控制的存储器时拒绝。顶层只负责接线时，按实例累计使用者。
- 只给顶层端口设预算。相同的 Xumi 预算合并并保留各处来源，不同值会报 `E_TIMING_CONFLICT`。普通 `input` 仍不能约束复位，`reset` 也不能约束普通数据。双沿、异步断言及异步断言后同步释放都不能使用本声明。
- [逻辑计数](../src/timing/reset.rs)按定义汇总，用已检查的父子控制连接把每个实例的使用者计入顶层。每个时钟控制的存储对象只算一次。它可能需要清空读口或禁止写入，数组内容仍需单独核验。未给出复位预算时不构造这份额外统计。

## 交给目标包

[SG13G2 1.2.0](../extensions/ihp/sg13g2/package.toml) 需重新制锁。原来的场景表仍有效，允许逐个端口迁移。若已在 Xumi 指定预算，须从场景中删除该端口，即使数值相同也拒绝同时提供。主钟关系及审核理由仍属工程。运行可信工程和任务前按[依赖说明](stage-57.md)准备三个固定角、OpenSTA、Yosys 和 Python。

```sh
pkg=extensions/ihp/sg13g2
work=$(mktemp -d)
"$exe" --extension "$pkg" --emit extension-lock -o "$work/lock"
set -- python3 -m xumi_tools extensions --extension "$pkg" --locked "$work/lock" \
  --run ihp.sg13g2:dual -- "$top" --lib "$lib" --compiler "$exe" \
  --timing "$t/budgets.xumt" --relation "$t/related.toml" --liberty "$XUMI_LIBERTY"
"$@" --out "$work/sta"
"$@" --verify-report "$work/sta/report.json"
```

该任务仍只支持两个上升沿理想主钟和可追溯的同步状态。它独立校验复位极性、逻辑负载数、每位 Q 的时钟域和 D 前的实际复位路径。同步链的清零门另核对具体引脚及极性。目标包缺少模型会拒绝，L0 能表达某个到达窗口不能说明任一目标都能分析它。

## 选择依据

基线 `774f9e66`，[验收判据](../experiments/stage63/README.md) `d7d26ef5`，保留工程摘要 `656843ce`。编译器候选冻结在 `1831db4e`，包冻结在 `5117da4d`。

| 轮次 | 结果 |
| --- | --- |
| [最小电路与边界](stage-63scope.md) | 13 组电路，两份候选各 42 项。将复位重构为同名普通输入后，即使两者都推断成相同的同步清零单元，专用声明仍能拒绝旧约束。允许普通 input 兼任复位会丢失这项检查 |
| [层次乘加](stage-63cross.md)与[双域握手](stage-61.md) | 乘加工程四种输出一致，4,096 拍和 14 步冷热请求对照。仅对 2,224 对端点中的 96 对复位路径做三角核验。双域工程对全部 62 对端点逐项核验，见下表 |
| [独立故障记录工程](../experiments/stage63hold/README.md) | 冻结后开放，低有效和高有效两根复位只在子级使用。首稿 `1abe383d` 通过。1,554 个事件和四路输出一致，三角共 60 项计时一致，收紧一根预算只产生预期的 6 项违例 |
| [独立 AI 修改](stage-63edit.md) | 两道题的两种写法首稿均通过，零修复。两场景共用预算后需修改的行数从 8、9 降至 2、4。样本仅四份，不能推断一般效率或真人可读性。16 次隐藏故障中，合法但错误的预算仍可满足时序，需对照独立工程要求 |

## 编辑与边界复查

[两轮计时](stage-63perf.md) 在常驻 V1 进程中各比较 120 对编辑。两份工程只改外置预算可复用全部硬件，编辑模块内的同一数值会重建顶层。按配对中位数，内联耗时约为外置的 1.20～1.25 倍。新进程未观察到相同趋势。经常由板级条件改变的预算适合放在独立文件。

首次默认构建中，两个 2⁶³ 位的自保持寄存器会在 64 位发布版中将复位负载总数绕回零。`73b3cd21` 修正了本地求和与重复实例的累加，超出可表示范围时在该预算来源报 `E_LIMIT`。其他引脚不受牵连。[调试和发布回归](../tests/reset_budget.rs)仅检查类型与预算，不分配或仿真这个规模的电路。

## 交付复核

[复测](../experiments/stage63/__main__.py) `87ba88f0` 逐项对照原场景、共用预算和按端口迁移的写法。两份电路各自的物理网表、单元、有效 SDC、每项建立与保持检查一致。不同约束文件的来源、映射元数据、重建标识分别保留。每份工程另查漏项、重复来源、数据冒充复位、错误极性、存储数和寄存器数，六类都拒绝。

| 工程 | 复位负载位数，发 / 收 | 相关场景实测 | 审阅场景实测 / 豁免 | 仅将发送复位上界改为 10 ns |
| --- | --- | ---: | ---: | --- |
| EventMeter | 6 / 6 | 372 | 360 / 12 | 372 项中 18 项建立违例 |
| [BufferedMeter](stage-64sta.md) | 8 / 6 | 462 | 450 / 12 | 462 项中 24 项建立违例 |

首次确认的四轮结果与后续复测不重复计数。原包的 [57](stage-57sta.md) 和 [61](stage-61.md) 场景已用新包重建。六组历史双钟结果不变。[所有数字](../experiments/stage63/results.json)可按下列命令复核，另外两种编译器的历史重建见[最小样本](stage-63scope.md)和[乘加工程](stage-63cross.md)。

```sh
cargo test --locked --test reset_budget --test io_budget --test timing_hierarchy
for suite in stage63scope stage63cross stage63hold stage63edit stage63; do
    python3 -m unittest discover -s "experiments/$suite" -t .
done
python3 -m experiments.stage63scope --compiler "$exe" --keyword reset --compare
for suite in stage63hold stage63edit stage63; do
    python3 -m "experiments.$suite" --compiler "$exe" --liberty "$XUMI_LIBERTY" \
        --out "$work/$suite" --compare
done
```
