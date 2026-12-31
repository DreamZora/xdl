# 交付末项，才能换源

使用[正式组件](../../stdlib/std/stream/group_arbiter.xum)时导入 `std.stream`，不需要试用库。先用两路示例在第 4 拍观察锁组：尽管 0 号源请求且下游就绪，1 号源仍在组内空拍，`grant` 和 `accepted` 都为 0。第 6 拍交付 1 号源的末项后才切换。

```sh
x=target/release/xumi
"$x" examples/std/group_mux.xum --library-root stdlib --sim examples/std/group_mux.jsonl
```

## 复验采样与写回

`frame` 把五路连续样本帧合并到一个输出，帧尾同时给出整帧和（8 位回绕）。在第 4 拍交付第 4 路的非尾项后，其他路已有请求，第 5 拍仍空一个周期等原来的源。到第 8 拍交付尾项，下一笔才能换到第 0 路。

```sh
x=target/release/xumi
d=experiments/stage168
"$x" "$d/frame.xum" --library-root "$d/lib" --sim "$d/short.jsonl"
"$x" "$d/writeback.xum" --library-root "$d/lib" --emit sv
```

以上命令使用[四轮冻结快照](lib/trial/group_arbiter.xum)及原来的 `trial.packet` 库根。现有调用方将导入行改为 `import std.stream as packet` 并以 `--library-root stdlib` 替换原根即可迁移。调用方传入自己的 `array Lanes[N]: T`，按低位到高位给 N 路数据，`src.valid`、`last`、`grant`、`src.ready` 各一位对应一路。输入握手前保持有效、数据与末项标志，空拍可以出现在同一组两次交付之间。[写回](writeback.xum)传入带地址的记录，每次握手就写一次，末项标志不参与地址译码。

```xumi
inst merge = packet.group_arbiter[T = Write, N = N](
    clk = clk, rst = rst, src.valid = valid, src.data = writes, dst.ready = take, last = last)
```

`grant` 是当前有效的独热选择，组内空拍时为零。同步高复位取消未完成组；复位沿前的引脚值不能算成交付。没有超时抢占，不能用于来源可能永久漏报末项而又要求其他请求继续的场合。若每笔可独立轮转，用正式的 [std.stream.arbitrate](../../stdlib/std/stream/arbitrate.xum)。

## 看逐项轮转在哪一拍换错

从仓库根执行。[两路输入](first.jsonl)中先受阻的第 1 路交付第一项之后，手写和整组版保持第 1 路。最后一条命令预期失败：逐项轮转在第 3 拍沿后将 `ready` 从应有的 2 变成 1。

```sh
set -- -P N=2 -P W=4 --sim "$d/first.jsonl"
"$x" "$d/plain/frame.xum" "$@"
"$x" "$d/frame.xum" --library-root "$d/lib" "$@"
"$x" "$d/item/frame.xum" --library-root stdlib "$@"
```

## 联合复验

宿主使用 Python 3.10+、Linux bubblewrap、Icarus 12 和 Yosys 0.52。设置 `x` 和 `jit` 为默认版、静态 ORC 版的程序路径，并提供对应正式库。脚本不依赖生成的参考代码；独立[发送者与调度模型](oracle.py)只接收工程名、参数和服务方式。

```sh
python3 -B -m experiments.stage168 "$x" --jit "$jit" --stdlib stdlib > /tmp/stage168.json
cmp /tmp/stage168.json experiments/stage168/results.json
```

- 仅开发时可用 `--simulation-only` 跳过外部硬件回放，或省略 `--jit` 跳过 ORC。这两种情况不比较完整报告。
- `plain` 是各工程手写的整组轮询，`group` 只把原题导入换成正式组件，核对展开身份并在正式库内注错，`item` 是逐项轮换。前两种使用同一输入和预期。逐项版按独立服务次序更新激励，不能按总交付数判断谁更快。另用 `tails` 让每个有效项都是末项，再按完全相同的激励和预期对照 `group` 与 `item`。
- 隔离环境只挂载显式文件和所需系统库。对照首错、修复、热改参、重复请求与四种输出的综合前后回放。本轮第三、四轮见[独立线路编码](independent/README.md)，原[命令匹配](hold/README.md)另作回归。详见[预登记](plan.md)和[选择与硬件代价](../../docs/stage-168.md)。

## 复查面积和关键路径

需完整 Git 历史、Python 3.11+ 和 [HX8K 工具链](../through172/physical/README.md)。从仓库根运行：

```sh
out=$(mktemp -d)
python3 -B -m experiments.stage168.cost "$x" "$out/physical" --stdlib stdlib > "$out/report.json"
cmp "$out/report.json" experiments/stage168/cost.json
python3 -B -m experiments.stage168.proof "$x" --library-root stdlib > "$out/proof.json"
cmp "$out/proof.json" experiments/stage168/proof/results.json
```

[物理比较](cost.py)从 `de0d78c8` 读取两份手写工程、原调用方和旧试用实现。在输出目录用 `.xum` 存放这些源码的副本，只调整旧库索引中的组件后缀，不改写原件。两路、五路各对比手写、原实现、冻结新实现与正式库。五路另做一次只替换仲裁控制、暂不替换数据选择的对照。所有配置用同一套独立输入和预期，检查整机映射、种子 1/7/41 的实际引脚、布线与位流读回。

- 报告里的 `bare` 不带测试夹具；`routes` 的 LC 和路径包含必要的夹具。首拍复位前不比较未知输出。
- 正式和冻结实现须保持满载每拍一项。两路和五路的 LUT4、触发器、最长逻辑级数、最慢同域路径不得超过对应手写值，五路至少节省 3 位触发器。旧版四个配置均不能满足这一组条件。
- [归纳检查](proof/README.md)用同一独立模型复查两套导入。封存的 `trial.packet` 只用于重放；正式交付仅含 `std.stream`，本次两个组件实现文件逐字节一致。原 `b5989853` 的结果在 `de0d78c8` 上复现。
