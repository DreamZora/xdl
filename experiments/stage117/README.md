# 先配成一条记录，还是先从两路中取一条？

两个组件都用同步高复位、上升沿，按非复位沿前的 `valid & ready` 交付。复位沿取消在途项，沿前引脚不额外屏蔽。生产者不能等到 ready 再置 valid；阻塞时保持 valid 和数据，直到握手或复位。使用 `import trial.flow`，编译时加 `--library-root experiments/stage117/lib`。

- [`flow.join[A = 8, B = 8]`](lib/trial/join.xum) 两路各一个槽，第 n 个 A 和第 n 个 B 配成一项。A 在高 A 位，B 在低 B 位，A 和 B 都是正整数。没有直通，最早在较晚的输入被接受的下一沿交付。弹出一对的同沿可独立换入任一端或两端。空槽可接收数据，满槽仅在本对交付时就绪。复位取消已接收的半对或整对。共 A+B+2 位状态。
- [`flow.merge[W = 8]`](lib/trial/merge.xum) 两路正整数宽度 W 相同的输入，零附加周期；`source_b` 为 1 表示选中 B。复位后同时请求时 A 优先；每次实际交付后另一路优先。阻塞期间锁定已选来源，后来者不得抢占。无输入有效时两路就绪都跟随 `ready_out`，`source_b=0`；至少一路有效时仅选中端的 ready 跟随下游。长期竞争且下游能前进时，每路最多等对手先交付一次。只有 1 位仲裁状态，不保存数据。
- 两者的无效 `data_out` 为零。均有从下游 ready 到输入 ready 的组合路径，禁止接成组合环。使用 `std.flow.cut_ready` 可切断反压，需另计两槽空间和满槽交付时的换入限制。两个组件都不能单独跨时钟域。

## 用同一批握手试跑

从仓库根运行。两个八拍短例共用一个时钟与同步高复位，输入在受阻时保持。第 2 个上升沿前只有 B 有效；下游仍然停顿。第 3 拍 A 到达。配对器在第 2 拍已经收下 B，合并器则须继续向下游提供原来的 B，不能切到刚到的 A。

```sh
d=experiments/stage117
for name in pair_words alternate; do
  target/release/xumi "$d/$name.xum" --library-root "$d/lib" --sim "$d/$name.jsonl"
done
target/release/xumi "$d/dispatch.xum" --library-root "$d/lib" --library-root stdlib --emit sv
```

[派发示例](dispatch.xum)把两个命令源合并，与下一份参数配对，再用 `std.flow.broadcast` 逐路送到处理单元和日志端。空闲时按既有命令接口只使 A 端就绪，因此 B 端的就绪与有效相与。这个额外兼容动作不属于合并器内部。

## 验收与代价

需要 Python 3.11+、默认 release 和启用 `llvm-orc` 的 release，以及 Yosys、Icarus、vvp。先按 [ORC 构建方法](../../docs/stage-7d3.md)准备 `jit`，按实际路径调整。Python 仅用于测试，不参与编译和解释。

```sh
xumi=target/release/xumi
jit=target/static-orc/x86_64-unknown-linux-gnu/release/xumi
d=experiments/stage117
python3 -m experiments.stage117 --compiler "$xumi" --orc "$jit" > target/flow-check.json
cmp "$d/results.json" target/flow-check.json
python3 -m experiments.stage117.cost "$xumi" "$jit" > target/flow-cost.json
cmp "$d/cost.json" target/flow-cost.json
```

[引脚参考](cases.py)按源端待交付项、两个已接收槽位或独立轮询次序计算沿前、沿后输出。各测 292 拍，含长停顿、连续 16 个沿同时竞争和单路复位取消。上游在复位沿前即使见到 ready 也不能将当沿算作交付。另用[独立派发账本](../stage97/components/state/traffic.py)逐笔核对两个下游。129 位观测口只在 ORC 上预期拒绝。其他路径均核对全部引脚，四种硬件文本都检查映射、原始层次、综合前后行为和组合环。[成本](results.json)中 `gates_ready_depth` 为直接门图再经 Yosys 通用综合后的最深反压路径级数。

[临时对照](cost.py)仅在有配对器、且顶层已屏蔽空闲 B 的派发工程中，分别去除空载归零和空载 B 就绪；两种处理在该工程的引脚上不可见。不能将这些变体替换为通用库版本。主验收加 `--library-root stdlib` 可改用已收录的两项组件，报告中的 `key` 从 `trial.flow` 变为 `std.flow`，其余逐项核对。

## 按接口成组接线和逐项编辑

[带方向的派发工程](links/dispatch_links.xum)使用第 116 阶段的 `connect`。顶层七个连接各包含正向数据、正向有效和反向就绪。以下接法明确指出相邻两个子实例的边界：

```xumi
connect select_cmd.dst -> add_arg.a
connect add_arg.dst -> send_both.src
```

[选择器](links/with_source.xum)在数据上方增加一位来源，[配对器](links/combine.xum)把参数拼在低位，[发布器](links/publish.xum)输出两条相互独立确认的记录。三个完整适配模块都用普通 Xumi 例化配套组件。平坦端口的组件本身不会自动获得方向接口。和[逐字段接线](links/manual/dispatch_links.xum)相比，顶层要人工维护的跨接口绑定从 21 条变为 7 条；时钟复位和适配器内部的字段仍需显式连接。

```sh
d=experiments/stage117
python3 -m experiments.stage117.links "$xumi" >target/links.json
cmp "$d/links/results.json" target/links.json
python3 -m experiments.stage117.edits "$xumi" >target/flow-edits.json
cmp "$d/edits.json" target/flow-edits.json
```

[接口测试](links/__main__.py)要求启用第 116 阶段连接的编译器。两种接线同为 33 FF、84 个组合单元、8 级；交换左右两源均能通过类型检查，但第 1 拍复位沿后的 `left_ready` 就会出现首差，不能依靠类型验证源端身份。[增量测试](edits.py)逐项比较新进程与常驻会话，两个叶模块分别局部改动再撤销，检查旧映射失效、错误修复和未覆盖参数的通知。两条命令均可加 `--library-root stdlib` 切换到收录版本，编辑报告中的来源键和对应位置也随之切换。

完整的端对端示例另见[双源压缩与短尾](frames/README.md)、[异步队列和日志](cdc/README.md)。后者需要与异步释放时钟域相符的复位语义，不能直接例化同步版组件。

## 比较替换前后的逻辑图

从仓库根运行第 113 阶段的命令，将库根按两侧分开传入。旧工程使用当时的三项试用组件，新工程按冻结输入使用本轮试用组件和标准广播。

```sh
target/release/xumi diff experiments/stage108/dispatch.xum experiments/stage117/dispatch.xum \
  --json --old --library-root experiments/stage97/components/lib \
  --library-root experiments/stage108/lib --new --library-root experiments/stage117/lib \
  --library-root stdlib
```

新版 `logic_ops` 增加四个，`register_bits` 保持 33。两个版本的 `data_log` 延迟都为 `null`：下游可停顿，不能把两处寄存器当成固定两拍交付。与[通用综合](results.json)核对时要区分逻辑图上的字级操作和综合后展开的单比特组合单元。
