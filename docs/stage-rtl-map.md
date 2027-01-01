# 双 RTL 输出映射

[8a 四种输出追溯](stage-8a.md#如何使用)已在 `--emit netmap` 上增加字级与门级直出对象。以下 `--emit map` 合同继续保留。

**[8a 与 9a 共用的映射前置](roadmap.md#映射前置验收)已通过。** Rust 可导出两个完整 RTL 文件共用的位置表。启用或关闭源码注释时，都能从 Xumi 的实例、位和驱动查到实际文件位置。[R4a](stage-r4a.md) 已将它用于跨模块接线检查。

## 一次生成一种 RTL 及其映射

开发版中，若只交付一种语言，用下面的写法。两个文件都必须是新文件，目录须已存在。跨格式核验会被拒绝；`--map` 不用于物理替换、直接网表或仿真向量。

```sh
out=$(mktemp -d)
xumi examples/blink/compare/Blink.xum --emit sv --map -o "$out/Blink.sv"
xumi examples/blink/compare/Blink.xum --verify-map "$out/Blink.sv.map.json" --verify-sv "$out/Blink.sv"
```

`xumi-rtl-target-map-v1` 的 `target` 是 `sv` 或 `v`。仅对应目标出现在 `outputs` 和位置字段中。要输出 Verilog，改用 `--emit v` 和 `--verify-v`。双语言消费者继续用 `--emit map`。固定配置 `export` 仍给双格式表，可改参 SV 仍用单独的参数化格式。详见[实现与验证](rtl-map-delivery.md)。

## 生成与核验

在仓库根目录使用相同的源码路径、参数、约束和输出选项。以下命令也可整体加上 `--no-source-comments`，将它放在 `set --` 的参数末尾。

```sh
cargo build --release --locked
set -- examples/mapping/TraceTop.xum --lib examples/mapping/TraceLane.xum \
    --timing examples/mapping/board.xumt --timing examples/mapping/right.xumt
target/release/xumi "$@" --emit sv -o target/top.sv
target/release/xumi "$@" --emit v -o target/top.v
target/release/xumi "$@" --emit map -o target/top.map.json
target/release/xumi "$@" --verify-map target/top.map.json \
    --verify-sv target/top.sv --verify-v target/top.v
```

`--verify-map` 重建并比较整份 JSON，接受对象键顺序变化，拒绝重复键。仅指定映射文件时不读磁盘中的 RTL。指定 `--verify-sv` 或 `--verify-v` 才逐字节核对该文件。成功时 `verified` 列明检查范围。映射不符报 `E_STALE_MAP`，RTL 不符报 `E_STALE_RTL` 并指向首个不同的行和字节列。失败退出码为 1。单次生成行为双沿 RTL 及其映射需一致使用 `--sim-rtl`。

[常驻请求](stage-7d2e.md#直接使用)用 `"emit":["sv","v","map"]` 同时得到三个产物。固定文件的 `--session` 接受 `{"emit":"map"}`。Rust 工程调用 [Build::rtl_map 与 verify_rtl_map](../src/rtl/mapping.rs)。仅请求普通 RTL 时不收集位置。会话联合请求复用同一份文本和相对位置，单纯文本缓存首次升级为带位置缓存时仍须重新渲染。仿真热循环不访问位置表。映射本身包含源文件名和位置，交付无注释的 RTL 时按需单独保管。

## 从端口找到实例和源码

以默认的 [TraceTop](../examples/mapping/TraceTop.xum#L7-L12) 为例。查询 `definitions.TraceTop.signals.a.drivers.drive`，`references` 只有 `left.value`。在同一定义的 `signals["left.value"]` 可查到父级线 `left$value`。再沿 `instances.left.pins.value` 回到端口，在 `paths["TraceTop.left"]` 指向的 `TraceLane$STEP$1` 中查 `signals.value` 和 `signals.count`。两个调用各自有状态，声明位置共享。寄存器的 `reset` 与 `next` 分开，声明和两个右值分别可跳转。

| `xumi-rtl-map-v1` 字段 | 含义与使用边界 |
| --- | --- |
| `definitions` | 每个可达特化存一份，保留原模块、文件、有效参数和调用。信号按原名索引，含角色、用途、域、位范围和声明区间。父级实例输出以调用点为来源，子级端口保留自己的声明 |
| `paths` | 从根起的完整实例路径到特化名。跨版本核对还要比较各层参数、信号角色和位。超过[路径索引预算](scale-baseline.md#双-rtl-映射路径索引)时整项为 `null`，可从 `top` 逐级走 `instances`。不截断后伪装成完整结果 |
| `sv`、`v` | 以整个输出文件为准。行列从 1 开始，`end_column` 不含终点，RTL 列按字节计。`name` 保留转义名尾部空白。位区间 `lsb` 和 `msb` 包含两端。驱动位置覆盖右值，源码位置取表达式根记号 |
| `generated` | 定宽临时线、复位释放链、同步器首级等带用途的生成对象。只在存在的目标中给出位置。SV 内联定宽表达式没有对应的 V 临时线声明 |
| `timing`、`timing_files` | 嵌入同一次构建的 L0 默认场景、时钟绑定、来源和接口预算，另存外置文件路径和内容摘要。`sta` 仍为 `not_run` |
| `sources`、`options`、`outputs` | 所选源码含库的原始字节摘要、注释和行为模式、各输出行数及 SHA-256。即使关闭注释后硬件完全相同，改动源位置仍须更新映射 |

引用列表按操作数顺序保留重名。它只描述直接读取对象，不推断电路意图或证明表达式等价。交换两个同宽输出仍可合法编译，须有原映射、独立激励或接线预期才能判定错误。

## 实测与边界

在 Linux x86-64、Rust 1.93.1、Icarus 12.0、Yosys 0.52 上复测修订 `dad02ec8e65e` 的编译器和[独立验收程序](../experiments/rtl_map/README.md#完整复测)。[结果文件](measurements/rtl-map.json)记录输入向量摘要、实际重建、首差、阶段位连接和目标文件摘要。

- **TraceTop** 的 10 次请求逐次与新进程核对映射、双 RTL、IR、时序。插入注释、关闭注释、仅右路参数改成 2、交换返回端、只改板级输入预算和恢复均符合预期。预算从 1.1 ns 改为 1.2 ns 后未重建硬件，旧映射被拒绝。新映射配旧 RTL 的反例也分别被拒绝。
- **独立行为** 每组 260 拍，解释器、SV、V 各检查 260 次沿后和 259 次沿前。错接首次出现在第 2 拍沿前，`a` 预期 255、实得 37。旧图对照指向 `TraceTop.xum` 第 9 行第 25 列，`TraceTop.a` 原读 `left.value`，现读 `right.value`。两份错误 RTL 经 Yosys 均查出 `TraceTop.left.value` 没有接到 `a`。
- **优化观察** 分别在有无注释的两种 RTL 上，核对 `proc -noopt`、`opt_merge`、`opt_clean -purge` 三个快照。一个寄存器定义对应两条实例路径，每条各有独立状态。每个叶的两个加法器合为一个并保留两个输出，异或经确认无负载后删除。缺少来源、驱动或位证据时判为未跟踪并终止。删除与未跟踪不计入存活覆盖。此项限定于该夹具和流程，尚未实现任意优化、工艺映射或布局布线后的通用反查。
- **Core32** 六模块分别开关注释，每次回读 SV 的 567 处、V 的 713 处位置，含引脚、返回线、驱动及定宽临时线。按 [R3 完整流程](../experiments/rv32/isa/README.md#从仓库根复测)对照 Sail 和 PicoRV32。解释器、ORC、双 RTL 和两份综合网表各通过 36 组、8,044 拍。与 [R3 记录](measurements/rv32-r3.json)相比仅两个编译器二进制摘要改变。
- **兼容性** 默认及 LLVM ORC 的 `cargo test --locked --all-targets` 分别通过 204 和 223 项，各跳过 3 项大型测试，再单独运行 [release 边界组](scale-baseline.md#复测)共 4 项通过。两版 Clippy 和格式检查通过。第五阶段 52 项及扩展组每种格式 36 个配置通过。用 `6888cf5d187a` 为基线执行[双 RTL 对照](../experiments/stage7d/check_formats.py)，10 组负载的两种格式和两种注释设置均逐字节一致，每种组合重放 148,955 个样本。没有测量新映射接口的吞吐或峰值开销。

后续 [R4a 检查](../experiments/axi_lite/replay.py)复用这些位置和实例路径核对通道和桥的连接。8a 再增加字级和门级直出对象，9a 增加目标相关对象。
