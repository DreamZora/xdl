# 第 126 阶段：带类型的握手、队列与分发

**把载荷类型传给组件，交付规则留在握手端口。** [命令派发](../examples/std/dispatch.xum)中，一条含枚举、标签和补码字段的 `Job` 经过仲裁、弹性槽、FIFO、流水和广播。给它增加 `alarm: bit` 只需改调用者的记录，五个组件都保留新布局，执行端和审计端可以独立停顿。

## 从一个端点接到另一个端点

使用正式根时写 `import std.stream`，编译和仿真都传 `--library-root stdlib`。先运行[九拍示例](../examples/std/README.md#一条命令两个接收端)。下面的 FIFO 在本域最多缓存两条命令。接口按照发送者的视角声明，`ready` 反向连接。

```xumi
import std.stream

module commands(in clk: clock, in rst: bit, sink src: Link, source dst: Link) {
    enum Opcode { Hold, Arm, Send }
    struct Job { op: Opcode, tag: uint[3], delta: sint[5] }
    interface Link { out data: Job, out valid: bit, in ready: bit }

    sync rising(clk) reset high(rst) {
        inst queue = stream.fifo[T = Job, D = 2](clk = clk, rst = rst)
        connect src -> queue.src
        connect queue.dst -> dst
    }
}
```

组件只认识本地的 `T`，按整项保存和选择，用 `T.zero` 输出空项。它不能读 `Job.op`，也不导入调用方的声明。接口字段仍在每个模块内完整定义。查看 `--emit ir` 的 `type_parameters`、寄存器和端口布局，可以同时核对嵌套字段、位序和实例特化。

[冻结试用根](../experiments/stage126/README.md)用 `trial.stream` 区分当时的实现。从仓库根直接运行：

```sh
d=experiments/stage126
target/release/xumi "$d/dispatch/dispatch.xum" --library-root "$d/lib" --sim "$d/dispatch/short.jsonl"
target/release/xumi "$d/audio/monitor.xum" --library-root "$d/lib" --sim "$d/audio/short.jsonl"
```

### 选择缓冲还是流水

所有端点都是 `out data: T, out valid: bit, in ready: bit`。按**非复位上升沿前**的 `valid & ready` 登记一次交付。受阻的源保持数据和有效；无效的输出数据为零。同步高复位沿取消未交付的项，不组合屏蔽沿前输出。首次复位前不能假定状态为零。B 是一项载荷的位数。

| 组件与端口 | 最早交付和阻塞条件 | 状态位 |
| --- | --- | ---: |
| `slot`，`src → dst` | 无直通，下一沿可交付。旧项交付时可同沿替换 | B+1 |
| `fifo`，`src → dst` | D 默认 3。无直通，下一沿可交付。满时可同沿出入，`used` 含当前队首 | D×B + `$uint_bits(D)` |
| `pipeline`，`src → dst` | N 默认 2。无停顿时输入沿后的第 N 个沿交付。输入 `stop: uint[N]` 的位 i 只暂停第 i 级接收，0 为首级；已经有效的输出仍可被取走 | N×(B+1) |
| `merge`，`a, b → dst` | 直通。复位后同时竞争先选 a，受阻锁定，交付后另一端优先。输出 `source_b` 指示本次选择。空闲时两端 ready 跟随下游 | 1 |
| `broadcast`，`src → a, b` | 无直通，下一沿可交付。两个副本各确认一次，最后一端接收旧项时可同沿换入。慢端会阻塞下一项 | B+2 |

例化时显式绑定 `T`，D 和 N 均须为正。全部组件都组合反传就绪；加流水级不会切断这条路径。无停顿且源持续供数时，每个组件每沿最多接收一项，仲裁的两个输入合计一项。需要切断反压时另看[旧位宽组件](../stdlib/README.md#选择流控组件)。

## 迁移既有工程

- **保留旧接口。** `std.flow.stored`、`merge`、`broadcast` 和 `std.queues.fifo` 仍可按位宽调用。旧 `stored` 空时保留上一次数据，`stream.slot` 空时输出零；`flow.broadcast` 可有 N 个接收端，`stream.broadcast` 固定两端。`queues.delay` 的整链推进也不等同于逐级反压。
- **在真实边界换型。** [原监测器](../experiments/stage126/audio/legacy/monitor.xum)为两路补码输入分别调用 `as_uint`，广播后再按位段分离、调用 `as_sint`。[新监测器](../experiments/stage126/audio/monitor.xum)直接传 `T = sint[W]`，末端比较 `copies.a.data < 0`。保留逐脚工程时用 `src.data = value, src.valid = offer, dst.ready = take`，从 `src.ready` 读取输入就绪，从 `dst.data` 和 `dst.valid` 读取输出。外部编码不同才转换，不把同宽当同型。
- **同步切换依赖。** 按[库绑定](logical-libraries.md)把新键加入实际调用包，查 `--emit sources`、`--emit signature` 与实例路径。先复核绑定、来源和传递依赖，再按[工程锁流程](stage-131-project.md)更新并验锁。旧工程可继续使用原调用、根和锁；回退时一起恢复，不把新索引塞进旧锁。
- **跨域只在存储口打包。** [相机到显示端](../experiments/stage126/imaging/README.md)发送时 `pack` 一次，读出后 `Grid(link.data)` 一次还原行列和符号。两域要求异步断言、各自同步释放。直接例化同步复位版会在 `show.rst` 报 `E_RESET`。工程内 `async_slot[T]` 配合真实异步 FIFO，通用同步原件另按每域释放后的握手记录重放。

## 类型检查能提前发现什么

[命令对照](../experiments/stage126/__main__.py)使用 `d45a5c3b`，载荷与接口沿用第 115、125 阶段；[基础字对照](../experiments/stage126/audio/__main__.py)使用 `0ff6efc2`，显式传入 `sint[W]`、`uint[W]` 或 `bit`。库冻结于 `66c753b0`，公开回放为 `9867b6fe`、`dc58c33b`。以下故障各自撤回后恢复。

| 编辑 | 首个差异 |
| --- | --- |
| 仅将 FIFO 绑定到另一种同宽记录 | 在 `connect buffer.dst -> queue.src` 报 `E_TYPE`，注错版第 24 行第 37 列 |
| 把参考输入槽的 `sint[W]` 换成 `uint[W]` | 在[参考输入连接](../experiments/stage126/audio/monitor.xum#L17)报 `E_TYPE`，1 位仍拒绝 |
| 只在图像读口把 2×3 换为 3×2 | 位串版到第 43 个事件才把 7 读成 12。带类型版在[连接处](../experiments/stage126/imaging/typed/scan.xum#L30)报 `E_TYPE` |
| 交换两路同型命令的来源 | 可生成全部硬件。第 2 拍沿前 `service_ready` 应为 1，实为 0，解释与四种输出综合前后一致 |
| 接收端无条件弹出异步 FIFO | 两版均在第 52 个事件首次暴露，`src_ready` 从预期 0 变为 1 |

D 或 N 为零报 `E_PARAM`，不提供根时报 `E_IMPORT`。给默认命令增加一位告警时，原版也只需改一处，因为它已用 `$packed_width(Job)` 求宽。区别在于原版在两路入口各用一次 `pack`，出口要手动分离两份副本，内部不能拒绝同宽异型。新版本用八条接口连接，保留载荷到两个出口。默认两版均有 8 个定义，增加字段后均重建 8 个定义；恢复相同配置再请求可复用仿真计划。

## 行为与硬件代价

[复测入口](../experiments/stage126/README.md#复测命令与仿真边界)核对沿前、沿后、干净构建、热修改和全部输出。Yosys 0.52 执行 `synth -flatten -noabc`，Icarus Verilog 12.0 分语言解析并重放。下表每格为 **触发器位 / 组合单元 / 最长组合级**，取 SV。最后一列是第二个接收端到第一个输入的反压级数，两版相同。

| 项目 B / D / N | 每版拍数 | 原位宽写法 | 带类型写法 | 反压 |
| --- | ---: | ---: | ---: | ---: |
| 命令 6 / 1 / 1 | 515 | 30 / 73 / 11 | 30 / 89 / 11 | 9 |
| 命令 8 / 2 / 2 | 518 | 56 / 113 / 16 | 56 / 142 / 15 | 11 |
| 命令 10 / 3 / 2 | 519 | 84 / 173 / 14 | 78 / 177 / 15 | 11 |
| 命令加告警 11 / 3 / 2 | 519 | 91 / 183 / 14 | 85 / 188 / 15 | 11 |
| 命令 70 / 5 / 3 | 523 | 719 / 1,018 / 18 | 710 / 1,078 / 18 | 13 |
| 监测 1 / 1 / 1 | 336 | 10 / 44 / 12 | 10 / 50 / 12 | 8 |
| 监测 8 / 3 / 2 | 340 | 70 / 155 / 15 | 64 / 157 / 16 | 10 |

默认命令 519 拍接受 209 项，执行端交付 183、复位取消 26，审计端交付 185、取消 24。满 FIFO 同沿换入 175 次。默认监测 340 拍接受 129 项，仪表交付 115、取消 14，录音端交付 116、取消 13。命令五档每版 2,594 拍，监测两档每版 676 拍。四格式综合前后分别有 80 和 56 条正常回放；后者含无符号和单比特变体。双钟图像两版各 5,124 个事件，302 次接受、288 次交付、14 次取消；发送端同步原件另验 1,021 拍，接收端另验 988 拍。

[带类型 FIFO](../experiments/stage126/lib/trial/fifo.xum)用 D 个寄存槽和占用计数，弹出时整体向队首移动，按弹出后的占用量决定写入位置。没有读写指针，但增加移位选择和装载译码。原版深度 2 有专用双槽写法，其他深度用环形存储。因而不能把面积差归结为类型参数本身，也不应把寄存器队列当作深 RAM。默认命令改用直接门级输出后，原版为 82 / 167 / 13，新版仍是 78 / 177 / 15。通用综合不预测物理时序或亚稳态。

## 收录依据与独立运行

[预登记](../experiments/through136/README.md) `8f665307`。[独立验收](stage-126-hold.md) `27b202f6` 在冻结后迁移了五个组件，另有两份配对修改。结合上面的反例、两个单域工程和跨域适配，支持按 `std.stream` 收录五个模块。协议回执、异步槽、打包策略和工程调度留给调用方。冻结根只供显式接入和历史回放，正式目录按[标准库索引](../stdlib/README.md)使用。

`0ff6efc2` 的原生程序在未挂载 Python、仓库或包缓存的环境中导出两条单域链的四种硬件，完成命令 9 拍、监测 10 拍和图像 19 个事件的解释检查。另用[静态 ORC](stage-7d3.md#静态单文件构建)的链接方式构建同一修订的开发配置，在无系统库环境核对命令 519 拍、70 位命令 523 拍和监测 340 拍。129 位命令和显式双钟事件均按预期拒绝 ORC；双钟使用事件解释器。
