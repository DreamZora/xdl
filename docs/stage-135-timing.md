# 用 xumi 检查映射后的路径和时钟关系

先导出单钟设计的约束，核对板级预算；再选择目标、Liberty 与工具，实际做一次映射和时序分析。下面两条命令使用同一个 PipeAdd，第二条会在运行 OpenSTA 前核对第一条生成的 SDC。

```bash
xumi=target/release/xumi
out=$(mktemp -d)
"$xumi" timing examples/stage10/xumi.toml --export-only --out "$out/sdc"

tools=(--target extensions/ihp/sg13g2_v131_native/target.toml
       --liberty "$libs" --yosys "$(command -v yosys)"
       --abc "$(command -v yosys-abc)" --sta "$(command -v sta)")
pipe=(timing examples/stage10/PipeAdd.xum --timing examples/stage10/p10.xumt
      --timing examples/stage10/ports.xumt)
"$xumi" "${pipe[@]}" "${tools[@]}" --check-sdc "$out/sdc/design.sdc" --out "$out/pipe"
"$xumi" "${pipe[@]}" "${tools[@]}" --verify-report "$out/pipe/report.json"
```

- `--export-only` 不需要外部工具。状态 `not_run` 表示仅生成约束。单钟 SDC 保留原逐位最早、最晚延迟和成组负载写法。`--check-sdc` 只比较生成字节，不执行输入文件中的命令。
- 用 `--liberty DIR` 提供[原始模型](../experiments/sta_probe/ihp/README.md#复现)，或对各个文件重复 `--liberty FILE`。默认测目标中所有角；可重复给 `--corner NAME` 选择子集。映射角的文件始终必需。数字单位、模型内容、实际库名和 OpenSTA 版本必须符合目标合同。外部工具需 Linux、procfs，单次调用限时 240 秒。
- `--out` 只接受新目录或空目录。查看 `report.json` 中每个角的 `min.worst`（保持）和 `max.worst`（建立）；`start_sources`、`end_sources` 指回源码。时钟、预算、到达和要求时间以 fs 计，`slack_ns` 另保留报告原文。从 `resources.aliases` 查物理寄存器别名，`checks` 或 `points` 查逐对结果。`--verify-report` 从相同输入重新运行并核对报告和每份工件；发现源文件、工具、角或日志变化就拒绝旧结论。

## 两个时钟如何选入口

```bash
"$xumi" clockpaths examples/clocks/level.xum --timing experiments/stage24/generated.xumt \
  --relation experiments/stage24/generated.toml "${tools[@]}" --out "$out/level"
"$xumi" timing examples/stage61/EventMeter.xum --lib examples/stage61/Toggle.xum \
  --timing examples/stage63/budgets.xumt --relation examples/stage63/reviewed.toml \
  "${tools[@]}" --out "$out/dual"
```

**只查两级同步链**用 `clockpaths`。需两个完整的时钟声明，不接收 I/O 预算。根据实例控制连接、同步器标记、Q/D 引脚及实际时钟极性检查每级的 min、max。按两个波形的相位和周期最大公约数复核参考沿。外接二分频必须有真实分频器及反相反馈，源时钟和目标时钟均为零相位、半占空比。这个板级假设不改变 Xumi 硬件。详见[时钟关系合同](stage-24.md#时钟关系与检查范围)。

**连同全部数据和同步复位路径一起查**用 `timing --relation`。要求两个直接上升沿主钟、完整 I/O 预算、无 RAM、锁存或异步复位。复位预算可用 `.xumt` 或关系文件的 `[resets.端口]`，不能重复。关系 `related` 必须给出共同相位依据。两个入口都接受 `unknown` 和 `asynchronous`；后者只允许给出理由并逐一列举 `chains[].first` 的源到首级路径，不能切掉第二级或复位路径。

| 退出码 | 结果 |
| --- | --- |
| 0 | 导出 `not_run`、同步链 `checked` 或映射检查 `met`，按各自范围解释 |
| 1 | `violated`，保存真实负裕量。同步关系未决时还须查看 `unresolved` |
| 2 | `error`，输入、工具、回读、覆盖或归档不符，诊断写 stderr |
| 3 | `unresolved`，仍有未定关系的首级路径；正裕量不足以签收 |

映射检查从实际连线反推每个启动与捕获端点对，按每对最差建立和保持分别查询。核对六位和十二位有效 SDC、实际时钟、端点、沿、外部延迟及 OpenSTA 原始秒值。对确有证明的常量输出和未用输入单列证据，复位前未知不能按零处理。其余缺项阻断结论。单钟限无复位上升沿，支持按无镜像 1R1W 检查后展开为寄存器的 RAM；不代表硬宏时序。

## 迁移和实测

`timing` 可直接读工程清单，复用工程输入、已有锁及实例可见性检查，不运行工程测试。项目已有 `[target]` 时不能覆盖。早期目标如 [stage10](../examples/stage10/xumi.toml) 可直接导出；分析还需要声明模型名及摘要的目标。可像首例一样直接给顶层源码和原约束，也可在自己的工程中选择原生目标的三个配置文件并重新验锁。

旧 Python 入口保留用于历史回放。原生入口不取 `--compiler`，工具路径和目标必须显式传入，`clockpaths` 也默认检查目标全角。报告用 `xumi-native-sta-v1`，不能与旧归档混验。历史包的硬编码模型和门脚配置移到原生目标数据；通用驱动不按厂商名分支。

[无 Python 隔离复测](../experiments/stage135timing/README.md)用 Yosys 0.52、OpenSTA 2.0.17 和 SG13G2 快、典型、慢三个角。下表计数均为**每角**，违例按实际出现的角列出。

| 输入 | 实测 / 豁免 | 观察 |
| --- | ---: | --- |
| PipeAdd 10 ns | 82 / 0 | 最差保持 +0.127701 ns，建立 +8.533904 ns |
| 周期改为 1 ns | 82 / 0 | 慢角建立 16 项违例，最差 −0.466097 ns |
| 仅将输出 min 改为 −0.2 ns | 82 / 0 | 快角保持 5 项违例，最差 −0.022299 ns |
| 2×2 掩码 RAM | 64 / 0 | 保留四个字位和两个读结果寄存器 |
| LevelBridge | 未决 4 / 0，异步 2 / 2，二分频 4 / 0 | 目标下降沿为 3 ns 时一级建立窗口 3 ns；二分频窗口 10 ns |
| EventMeter | 120 / 4 | 两条跨域首级获豁免，12 个状态位和 12 个非时钟引脚单独核对 |
| Recovery，MODE=1 | 196 / 0 | 15 个计时端口位，2 个常量，1 个未用输入；其中 uncertain 只在复位后恒零 |

理想时钟的映射分析不含布线寄生、恢复移除、亚稳态或 CDC 协议证明。核对布线后的指定捕获脚和可执行模型另用 [xumi coverage](stage-135-coverage.md)。
