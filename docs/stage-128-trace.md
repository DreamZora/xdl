# 第 128、131 阶段：追踪首差和验证未保存修改

两个输出位宽相同，即使接反也能编译。先用 `xumi assist` 查哪些观测出错，再用 `xumi trace` 查相应位从哪里来。两条命令在同一个程序里运行，不要求安装 Python。输入是源码、显式依赖和用户自己的 JSONL 预期；静态查询也可读取导出的 IR。

## 用一次首差定位，拿完整轨迹判断修复

从仓库根构建，切到[同宽交换题](../experiments/stage128trace/assist/README.md)。故障包只能创建新文件，下面将结果写进新的临时目录。

```sh
cargo build --release --locked
xumi="$PWD/target/release/xumi"
out=$(mktemp -d)
cd experiments/stage128trace/assist
"$xumi" assist top.xum --sim vectors.jsonl --capture "$out/fault.json" > "$out/base.json" || test "$?" = 1
"$xumi" trace top.xum --mismatch "$out/base.json" --bit 2
"$xumi" --replay-bundle "$out/fault.json"
"$xumi" assist top.xum --sim vectors.jsonl --baseline "$out/base.json" --replace top.xum=partial.xum || test "$?" = 1
"$xumi" assist top.xum --sim vectors.jsonl --baseline "$out/base.json" --replace top.xum=fix.xum
```

预期为 `left=a`、`right=b`。第 1 拍两输入相同；第 2 拍 `left` 期望 2、实得 6。差异掩码 `0x4` 指向第 2 位。查询从 `Pair.left` 回到 [top.xum 第 2 行](../experiments/stage128trace/assist/top.xum#L2)的 `b` 引用。接线意图来自测试预期，静态图只回答这条线可能依赖谁。

| 版本 | 4 拍、8 个观测中出错数 | 消除 / 保留 / 新增观测 | 消除 / 保留 / 新增错误位 |
| --- | ---: | ---: | ---: |
| 原版 | 6 | — | — |
| [部分修补](../experiments/stage128trace/assist/partial.xum) | 3 | 4 / 2 / 1 | 7 / 3 / 2 |
| [完整修补](../experiments/stage128trace/assist/fix.xum) | 0 | 6 / 0 / 0 | 10 / 0 / 0 |

部分修补让原先正确的第 1 拍也出错，`introduced.first` 与 `bits.introduced.first` 都指向这一拍。报告按 `(sample, phase, signal)` 对齐，`changed_but_wrong` 表示同一观察点仍错但实际值已变；`bits` 再在各点上逐位统计。整口 `null` 没有具体错误位，单列 `unknown_observations`。完整修补只替换一个文件中的两处连接，未改变端口，也未引入状态或额外周期。

### 怎样读重放结果

- `assist` 输出 `xumi-assist-v1` JSON。原版结果在 `simulation`，有草稿时另给 `candidate`。退出 0 表示查询成功或最终选中的版本全部观测匹配，1 表示仍有差异，2 表示请求、输入或基线无效。有限回放不证明等价。
- `--sim` 保留 `before` 和 `expect` 两种观测；`--events` 逐行给出完整电平，只比较事件后 `expect`。选其一，提供 1 至 100,000 行，至少一个带预期的观测。沿用 V1 的端口声明顺序确定首差，同一快照从初态复跑完整轨迹，后续预期仍逐条校验。
- `by_pin` 包括全部差异。按相位、信号、掩码挑选 `witnesses` 时优先覆盖不同相位与引脚，默认最多 12 组，可用 `--witnesses 1..32`。未展开的组数见 `omitted_groups`。候选驱动的完整表达式所在行见 `possible_drivers`，不能把其中每一行都当作故障。
- `--replace SOURCE=DRAFT` 可重复。每份草稿须对应不同的原工程源码，不改磁盘原件，不引入新的来源集合。`--baseline` 绑定工作目录、程序、原请求、源码、激励、镜像、时序输入和工作区身份；换版本、改原件或改预期后须重新建立基线。与旧脚本分开建立报告，不复用旧环境的基线。
- `--capture` 保存原版失配，先复验再创建，不覆盖已有文件。包内含源码和激励，分享前确认内容。用 `--replay-bundle` 可离线复现；加 `--verify-files` 同时核对当前输入。此处退出 0 表示原故障已复现。修改原输入后，基线和验文件重放均报 `E_STALE`。

## 从一个信号或一位向两侧查

下列命令均从仓库根执行，`xumi` 变量指向本次构建。

```sh
p=experiments/round4/repair/sources
"$xumi" trace "$p/Pair.xum" --lib "$p/Slot.xum" --lib "$p/Join.xum" \
    --path addr_in --sample 3 --phase before --direction downstream --bit 4 --json
"$xumi" assist examples/imports/AlarmPanel.xum --library-root examples/imports -P W=9 \
    --path AlarmPanel.supply.flags.held --sample 3 --bit 7
"$xumi" trace examples/storage/ram.xum --path q --sample 3 \
    --expected 255 --actual 0bx1x1x1x1 --json
```

第一例从第 3 拍沿前 `addr_in[4]` 到沿后 `Pair.aw.data[4]`，再到第 4 拍沿前 `Pair.addr_out[4]`，不会串到数据槽 `Pair.w`。第二例同时列出声明、实例来源、同一声明的其他实例、库绑定、上下游候选及可能影响的顶层输出。第三例两侧已知的位都相同，`data_diff=0x0`，已知性差 `known_diff=0xaa`，停止于 `read_old` 读口。

- 顶层信号可省略顶层名；子实例须给完整路径。样本从 1 起，最低位从 0 起。`--mismatch` 接受 `--sim` 的数值型 `E_MISMATCH` 文本，或含该诊断的 V1 / assist JSON。`--expected` 和 `--actual` 成对给出，支持整数、完整 `0b...x` 或 `{"value":85,"known":85}`；未知位的数值必须为零。
- 默认沿后、向上游，可指定 `--phase before`、`--direction downstream` 和 `--edge rising|falling`。隐式采样只接受组合或单钟同步电路；组合电路没有沿前值。寄存器的旧值跨拍传递，组合信号和输入不自动继承。拼接和切片按位传递，加减乘保留低位影响；条件及两分支都可能参与。
- `scope=static_candidates` 表示静态候选。每行的 `parent`、`via`、`reference` 可回查前一步。`--history 0..32` 默认 1，`--limit 1..4096` 在 trace 默认 48、assist 默认 192。首态、存储、释放链和查询限额的停止原因在 `stopped`，可同时出现。层次最多 20,000 条实例路径。
- `trace` 的第一个参数可换成 `--emit ir` 保存的单模块或工程 JSON。加 `--netmap FILE` 可附门级线名与位置。**用当前源码核验整份映射**：给 `.xum` 时重新展开并验证保存的完整 netmap，哪怕只改了叶文件注释也会拒绝旧映射。只有 IR 时只能核对双方共享的层次、定义、位宽、声明和驱动引用等结构信息，不能据此确认磁盘源码未改。生成文件本身另用 `--verify-map` 与对应的 `--verify-*`。

## 显式双钟与工作区

```sh
"$xumi" assist examples/clocks/level.xum --events examples/clocks/level.jsonl \
    --event 17 --path seen_out --history 3
"$xumi" assist examples/storage/xumi.toml --events examples/storage/rom.jsonl \
    --event 2 --path q
```

显式事件按实际控制接线向上游回溯。首个电平不产生边沿；停钟不按行号推进寄存器。双钟例在事件 17 同时触发两域，两级同步器和输入寄存器对应的最近更新依次是 17、14、6；第 46 个事件仍处在复位释放保持期。59 个事件、118 个观测中有 3 个整口未知，全部匹配。实际观测来自原生解释器；`driver_event` 只是候选表达式被采样的时刻。没有地址历史时，RAM 只展示可能写入的数据路径，不推断写入时刻。

工作区由 `xumi.toml` 提供参数与依赖，不与命令行的设计绑定混用。读取已锁工程时核验锁，原版和草稿分别检查包边界。ROM 例 5 次观测均匹配，读口的 `CODE` 初始化指向第 3 行；只改镜像文本也会因锁失配报 `E_LOCK`。跨包草稿改用父包的同宽镜像则报 `E_IMAGE`。

## 复跑依据

修订 `9502f9fb` 的默认 release 分别通过[隔离和开发机对照](../experiments/stage128trace/README.md)。隔离测试用新程序从输入直接生成诊断、IR、映射与故障包。开发机另用[四道公开题](../experiments/round4/repair/README.md)的独立模型核对 142 拍、851 个观测，原版 218 处差异，完整草稿均归零。四题默认首差查询 JSON 与旧静态图一致。[双钟 Relay](../examples/stage8c/Relay.xum)另核对 1,278 个事件、10,224 个观测，两处注错共出现 5,921 处差异，恢复两份源码后归零。这里没有测量实物时序或人类调试效率。
