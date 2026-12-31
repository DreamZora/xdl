# F74：逐字节选写完整和

从仓库根运行 `python3 -m experiments.stage144.baseline "$jit"`，指定带 ORC 的静态程序。只需宿主 Python 3.10+ 标准库。按[公开判据](../../docs/language-feedback.md#f74-独立的数组更新产生整宽中间值)计算 128、512、520 位各 400 拍，含沿前和沿后。输出为字节数、实际引擎、拍数和整宽中间线数。旧程序为 `3f2e46a8`；加 `--source FILE` 检查相同端口及参数的其他实现。

## 从整宽写回改为一次并行构造

对照[原稿](Trial.xum)和[集合写法](collected.xum)。在 `for i in N` 里为 `lane[i]` 单独选择保留或覆盖；退出循环后一次收齐 `array_collect(Bytes, lane)`，再统一提交。支持该候选的程序可直接运行：

```sh
d=experiments/stage144
"$jit" "$d/collected.xum" -P N=65 --emit sv
python3 -m experiments.stage144.baseline "$jit" --source "$d/collected.xum"
```

[固定列举](variants.py)只做 64 字节对照，手列 `array_of(Bytes, lane[0], …, lane[63])`。原稿和集合写法用同一份源码切换任意合法 N。前四拍复位、装满、禁写字节但产生进位、再只覆盖首尾。第三拍 q 与上一拍相同而 carry 必须为 1，能检出只禁止进位的错误。

## 先固定比较方法

- 同一逻辑测试使用两份第 143 阶段程序和三份候选程序，各保留自己的可执行文件。基线和副本运行逐项写入，候选分别运行相同源码、并行构造和固定列举。每次都核对 400 拍独立预期和实际引擎，不以两引擎互相作答。
- 功能和四种硬件输出覆盖 128、512、520 位，额外以 64 位输入检查窄算术路径。检查中间值、寄存器、每个字节的双 RTL 位置和 SV 行数；仅相同实现之间比较生成字节。测量中包含 512 位和 64 位，不将 64 位输入误报成含 128 位加法进位的窄题。
- 每窗绑定一个逻辑核，先定 10、12。每档至少 12 轮，交错起跑位置。比较新进程从启动到核完全部轨迹、同一常驻进程的首次请求和首次计划复用。统计首诊断、修复和增量改变宽度到首个通过检查的单拍，并用独立探针分开测编译、执行与数据转换；固定列举只接受 64 项，不参加改变项数的横比。
- 每窗以两份旧版的逐轮几何均值作基线，报告候选与其相对差异的中位数和两份旧版的差异。只有两窗都快于同版波动才支持提速；若慢过 5% 且两窗均超出基线波动，应先分解等待再作判断。固定列举的历史差距不是目标值。

## 按结构和行为复核

`old` 为第 143 阶段静态程序。以下从仓库根运行；第一条可以省略第二个程序先检查旧链。需要 Python 3.11+、Linux，硬件另需 Yosys、Icarus 和 vvp。

```sh
python3 -m experiments.stage144.structure "$old" "$jit" > target/f74-layout.json
python3 -m experiments.stage144.hardware "$old" "$jit" > target/f74-cost.json
```

- [结构](structure.py)按 IR 的 `role=wire` 统计具名临时位数，不把它算成触发器位。核对双 RTL 和映射、每个字节的来源、计划写入的最后一个字节以及旧链中途的整行。显式观察中途行时，必须恢复该快照。常规导出只允许保留 `row[0]` 与 `row[N]` 两个端点。另用 `xumi diff` 对照掩码为零时不采进位的错误实现。
- [硬件](hardware.py)每种输出检查复位前未知位、各拍沿前和沿后，包含两种 RTL 独立解析。Yosys 通用综合为 `synth -flatten -noabc`；综合网表导出前用 `clean -purge; splitnets` 仅拆内部连线，拆前后核对引脚、单元及路径级数。相同输入下同一格式的产物逐字节相同时只回放一次，后续项注明来源。

## 实测迭代与回放

在对应的源码修订上分别[静态构建](../../docs/stage-7d3.md#静态单文件构建)，在 `cargo build` 命令加入 `--example engine_reuse`，保留程序与同批探针。将 `prior` 设为旧版 `release/examples/engine_reuse`，`probe` 为新版的同名探针。以下命令不覆盖已有测量，需 `/proc`、`taskset` 和允许执行的临时目录。

```sh
python3 -m experiments.stage144.measure "$old" "$prior"
taskset -c 10,12 python3 -m experiments.stage144.measure "$old" "$prior" \
  --run "$jit" "$probe" target/f74-windows.csv
```

[逐轮协议](measure.py)把各组程序复制到独立目录。CSV 的 `old`、`repeat` 为旧程序的独立副本；`chain` 为同源码新程序，`collect`、`listed` 分别为新程序的参数化构造和 64 项固定列举。各窗分别取 64 位和 512 位，交错轮换组顺序，含双引擎。时间列为 ns：

- `cli` 从启动进程到完成 400 拍并退出，含外部命令编排；`first` 和 `hot` 为从发出常驻 V1 请求到收齐完整回复的时间，前者含剩余启动开销，后者须命中计划。记录子进程 CPU 时间、调度等待和此时常驻峰值 `peak_kib`。两种入口均逐字节核对完整 JSON 和独立预期。
- 沿用常驻进程，以未保存的源码把 `+&` 改为 `+%`，`fault` 是收到少一位的诊断所需时间，`repair` 是恢复原稿、复用计划并收到第一拍结果所需时间。`edit` 则改变字节数 8→9 或 64→65，要求重新编译并验第一拍；固定列举不适用。`sv` 为另启 CLI 到写完 SV 的耗时。
- [独立探针](../../examples/engine_reuse.rs)预先检查输入，再执行两次。第一次的 `init` 为引擎初始化，ORC 再分 `lower`、`parse`、`optimize`、`compile` 及随后单独的 `prepare`；`kernel` 为第二次从初态执行与采集，`convert` 为还原成按端口排列的整数。两次均完整验收。`object_bytes` 指本机目标文件，不含静态链接的宿主原语。解释器直接使用具名输入，不把两条内核当成相同的用户等待。

### 分辨是编译变慢还是第一拍变慢

前一轮测量的改参包含从新图执行第一拍的时间。进一步在两个逻辑核各运行 101 轮交错的[常驻请求](edits.py)，同一组会话跨轮复用。每个核、同一种输入宽度有两个旧版进程和一个新版进程，各用独立副本。只执行解释器，不把 JIT 初始化引入这个比较。

```sh
taskset -c 10,12 python3 -m experiments.stage144.edits "$old" "$jit" target/f74-edits.csv
```

沿用 `fault` 误改加法，`repair` 恢复原稿和首拍。然后把 N 增加 1：`build` 仅请求编译，`run` 执行刚编译的工程，`edit` 把 N 改回原值并启动首拍。另给每个前缀加入一次 `let saved[i] = row[i]`，`exposed` 测这份不允许融合的变体把 N 增加 1 的仅编译耗时，`restore` 恢复原源码及原 N。各列为 ns，带 `_cpu` 为进程 CPU 时间。命令行摘要按每组的中位数列出微秒和配对变化量。

### 回放后首次错误为何比重复错误慢

[诊断脚本](diagnosis.py)每个进程先成功回放两次 512 位题，再连续提交两次相同的错误，检查 `E_TYPE` 和具体列。在发请求前和收到完整回复后，分别读子进程的 `/proc/PID/stat` 第 10 项。使用 Linux/glibc，保持 `MALLOC_MMAP_THRESHOLD_` 未设置，从仓库根执行：

```sh
taskset -c 10,12 python3 -m experiments.stage144.diagnosis "$old" "$jit" target/f74-fault.csv
```

三种路径交错运行，均为两窗各 12 轮。`request` 为原错误请求，包含旧激励文件；`build` 保留相同的源码改动但不附仿真；`heap` 保留原请求，仅把该诊断子进程的 glibc 映射阈值设为 2 MiB，用于区分大块分配带来的影响。这个参数不用于正式样本或部署。CSV 的 `fault` 和 `again` 分别为第一次、第二次报告错误的等待（ns），`_cpu` 为子进程 CPU 时间（ns），`_minor` 为子进程次缺页次数。
