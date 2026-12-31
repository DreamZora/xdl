# 派件台：沿前认领、逐段交付

[登记与判据](plan.md) · [独立有序队列模型](oracle.py) · [显式实现](plain/desk.xum) · [独立修改题](TASK.md)。

每个通道的 `offer_X` 与 `room_X` 在上升沿前同时为 1 才接受 `label_X`；`valid_X` 和 `take_X` 同时为 1 则交付 `data_X`。同步高复位取消未交付项。各通道独立，以免相邻段掩盖握手错误。

| 后缀 | 用途 | 容量 | 空时直通 | 满队交付能否同拍换入 |
| --- | --- | ---: | --- | --- |
| f | 发件前寄存 | 1 | 否 | 能 |
| h | 入口突停暂存 | 1 | 是 | 不能 |
| b | 双向隔离的回送口 | 2 | 否 | 不能 |
| r | 回单存储 | D | 否 | 能 |
| p | 低延迟回单存储 | D | 是 | 能 |

从仓库根执行，替换 `x` 为对应程序。短例 16 拍，D=3；第 1 拍复位，第 2 拍即交付 h、p，其他三路暂存。第 16 拍各路均有待接收项，可观察三路满槽同拍换入与两路保守反压。

```sh
x=target/release/xumi
d=experiments/stage148queuehold
"$x" "$d/plain/desk.xum" --sim "$d/short.jsonl"
```

## 检查组件和独立修改

[组件实现](typed/desk.xum)在入口按同一布局拆成记录，出口再打包成原引脚。要手工试用，从仓库根传入显式的库根：

```sh
"$x" "$d/typed/desk.xum" --library-root experiments/stage148queue/lib --sim "$d/short.jsonl"
python3 -B -m experiments.stage148queuehold "$x"
python3 -B -m experiments.stage148queuehold "$x" --cones
```

宿主需要 Python 3.10+、Yosys、Icarus Verilog 和 vvp。脚本对每个深度各运行两版 11 位起点与两份原始 13 位答卷。普通版程序验证解释器，带 LLVM ORC 的程序加 `--orc` 另查 ORC。加 `--simulation-only` 跳过外部硬件检查；`--cones` 则只保留单个通道的输出，其余输出改为常零，比较 D=3 下各通道的通用综合成本。组件进入标准根后用 `--std stdlib` 换为正式导入；另一个试用目录用 `--trial DIR`，两者均不修改磁盘原稿。

[完整结果与限制](../../docs/stage-148-queue-hold.md)。

11 位回放 D=3、5、8；13 位除这些相同压力下的回归，还以 D=7 补充一组未给过作答者的流量。每档另有停钟电平试验，先只翻转空通道的 offer，再只翻转满通道的 take，分别核对数据和反压的组合依赖。完整模式共 14 行 JSON，每种配置和实现一行。额外 `--cones` 模式只比较 D=3 下的 SystemVerilog 通用综合。
