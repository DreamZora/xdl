# 第 177 阶段：原生波形与首差回查

已知有问题的时段时，只取关心的信号。下面从[双钟工程](../examples/r8/system.toml)的第 11386 个事件开始看串口；仍从第一行复位重放，不截断输入：

```sh
tmp=$(mktemp -d)
set -- examples/r8/system.toml --events examples/r8/boot.jsonl \
    --probe R8Top.uart_tx --from 11386 --to 12485 --out "$tmp/uart.vcd"
xumi wave "$@"
xumi wave "$@" --check
```

- 显式指定源码和依赖，或给工程清单及可选的 `--config NAME`。使用所选配置的源码、实参、镜像、时序与库绑定；另外给激励路径，不代跑清单测试。波形使用原生解释器。
- `--probe` 可重复。默认取顶层端口，省略隐式时钟。用 `--probe 'top.u.q[1].data[7:4]'` 依次选实例、数组元素、字段和字段内位段，包含两端。普通顶层信号可省顶层前缀。生成实例可直接用源码下标，如 `chain.u[1].q`；索引的 `signal` 保存对应展开名 `chain.u$gen$1.q`，可交给 `trace --path`。路径不存在、重复、越界或无法观察时拒绝。
- `--from`、`--to` 是一基行号，含两端。输出窗口不限制预期检查。想只看首差，换成 `--on-failure --history 2`，最多保留前两行及失败行，沿前失败就截到沿前。默认历史为一行。没有预期偏差时不写文件，输入或设计错误另行报告。

## 从波形追到两次独立写入

```sh
d=experiments/stage161
set -- "$d/lanes.xum" --events "$d/lanes.jsonl"
xumi wave "$@" --probe lanes.r --probe 'lanes.q[7:4]' --probe 'lanes.q[3:0]' \
    --out "$tmp/read.vcd"
xumi trace "$@" --path q --sample 10 --history 9 --reference "$d/writes.json" --json
```

事件 8 的下降沿前，高四位为 `1010`，低四位仍是 `xxxx`。沿后读到 `0xa5`。用[独立写入要求](../experiments/stage161/writes.json)查来源：地址 1 的高四位来自事件 4 的来源 1，低四位来自事件 6 的来源 2。事件 8 同刻写的是地址 2，不能把最近的写入当成这笔读取的来源。

输入行 n 的逻辑刻度为 `2(n−1)`（提交前）、`2(n−1)+1`（提交后）；事件 8 对应 `#14`、`#15`。不推断物理延迟或纳秒。显式 `--events` 给齐时钟电平，首行建立历史，同一事件的两相位都使用本行的输入。隐式 `--sim` 不构造时钟电平，首个复位样本和组合样本只有后相位。VCD 的未知位逐位写为 `x`。

标准输出 `xumi-wave-v1` 区分 `passed`（每行检查沿后预期）、`observed`（未全部检查）及 `failed`。失配仍退出 1；将报告存入文件可交给 [`trace --mismatch`](stage-161.md)，见[实操](../.agents/skills/xumi/references/wave.md)。仅失败模式未触发时 `wave=null`。

## 防止误用旧波形

输出 VCD 和同名追加 `.json` 的索引都须为新路径。索引 `xumi-wave-index-v1` 将 VCD 标识符关联到实例、具体定义、源码位置、所属域及原信号上的绝对位范围，另存工程身份、源码及依赖内容、完整激励、首差与实际时窗。对同一命令加 `--check`，从当前输入重建索引并核对 VCD 内容；改了未选时段的激励也会失效。回查故障件时，`verified=true` 仅指文件匹配，故障仍使进程退出 1。遇到 `E_STALE` 先比对输入身份，再选新路径采集。

普通仿真不挂观察器。波形请求先按普通检查顺序核验整份激励或停在第一处偏差，再用同一执行计划和输入文本从初态回放到窗口结束。只为所选信号绑定观察槽，VCD 流式写出变化值，不积存全图时间序列。小窗口能减少编码和写盘，不能免去恢复状态所需的前缀。

## 从外部工具的位置找回 Xumi

```sh
set -- examples/mapping/TraceTop.xum --lib examples/mapping/TraceLane.xum
xumi "$@" --emit sv --map -o "$tmp/top.sv"
set -- "$@" --target sv --rtl "$tmp/top.sv" --map "$tmp/top.sv.map.json" --line 1 --column 8
xumi wave locate "$@"
xumi wave locate "$@" --instance TraceTop.right
```

前一条查询命中两个共享定义的实例，后一条约束为右路。生成实例的 `--instance` 接受源码下标或展开名，`instances` 始终返回映射中的展开路径。行和字节列从 1 起；`v`、`sv` 可带列，`rtlil`、`gates` 的网表映射按行解释。带回生成时使用的 `--no-source-comments` 或 `--sim-rtl`。先核对当前设计、映射与发生诊断的原文件；若报 `E_STALE_MAP` 或 `E_STALE_RTL`，应回到匹配的生成版本。查询成功仍须读 `status`：只有 `unique` 是唯一位置；`ambiguous` 保留多解，`unmapped` 表示没有记录，`needs_instance` 要求给出实际层次。

[公开验收与反例](../experiments/stage177/README.md) · [独立逐点对照与开销测量](../experiments/stage177/MEASURE.md) · [反查判据](../experiments/stage177/locate.md)

## 采集成本

[两窗原始数据](../experiments/through183/evidence/53143115477/177-perf.json)取自 `6bae1e72` 的普通构建，按[预登记](../experiments/stage177/MEASURE.md)在两个逻辑核各跑 12 轮。下表为 20,608 个显式事件的一次新进程请求。单独启动并取版本号的中位数为 2.33 / 2.32 ms，未从表中扣除。

| 请求 | 两窗墙钟中位数（ms） | VCD + 索引（字节） | 两窗峰值（KiB） |
| --- | ---: | ---: | ---: |
| 普通 JSONL 输出，第一份副本 | 89.79 / 89.26 | 无 | 9,124 / 8,972 |
| 14 根信号 | 70.32 / 70.19 | 646,072 + 6,238 | 12,236 / 12,280 |
| 1 根信号 | 37.44 / 37.21 | 293,468 + 1,432 | 12,236 / 12,384 |
| 仅失败，正常完成 | 18.93 / 18.86 | 无 | 11,176 / 11,160 |
| 仅失败，末行报错保留三行 | 31.48 / 31.46 | 240 + 1,647 | 12,328 / 12,352 |

定位已知信号可显著减小文件，但这次测量没有降低峰值内存。只要故障附近几个事件时用 `--on-failure --history 2`。普通 JSONL 和波形的交付内容不同，不据此计算仿真提速。常驻会话没有 VCD 入口。
