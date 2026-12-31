# R8　多时钟 MCU 与 FPGA

**完整配置的外部收发、复位与 GPIO 已通过 [ECP5 整机数字仿真](stage-33a.md)。另对 [HX1K 外设位流](stage-33b.md)做了独立解码验证。** [完整配置](../examples/r8/R8Top.xum)在同一份 RV32I/Zicsr 固件下启动两次，经历看门狗恢复、GPIO 回读、253 字节 DMA 和一次机器外部中断，最终从串行引脚模型读到 `52 38 0a`。关闭缓存或在三次发送请求期间停掉串行域时钟，最终 RAM 和串行字节仍然相同。外设停钟会推迟物理发送。固件写成功标志时，第二帧甚至还没有开始，因此必须独立检查线上的每一位。

## 集成前约定

沿用 [R7](../experiments/r7/) 两级流水、分离缓存、写回与失效，以及 [R6c](stage-r6c.md) 的 AXI4-Lite 控制、DMA、机器外部中断和共享 RAM。R8 验证完整逻辑配置及板级配置。基本系统、扩充外设和加速器分别保留为原工程的对照。器件资源、时序、真实外部观测分开报告，仿真与布线不能证明已经上板。

| 检查 | 输入与独立判据 |
| --- | --- |
| 时钟和复位 | 系统 25 MHz、串行域 12.5 MHz，两个上升沿域，共同低有效异步断言和本域独立两沿释放。数字回放改变相位、停钟时断言和打断释放。板级时钟来自同一振荡器，保留分频关系 |
| 存储与中断 | ROM 和 RAM 各 256 个 32 位字，原始地址分别为 `0x80000000` 和 `0x80004000`。固定 DMA 控制基址 `0x2000`。CPU 先修改源数据，经缓存维护交接，DMA 复制 253 字节并触发一次外部中断。核对物理写入、保护区、签名和 MRET。保留关缓存对照 |
| MMIO | 只接受对齐整字。地址 `0x2010` 读发送空间、写低字节入队，`0x2014` 读写 GPIO 的输出和使能并读回已同步的输入，`0x2018` 读复位原因，写 `0xa5` 启动或刷新、写零关闭，`0x201c` 写成功 1 或故障 2。检查读写副作用及错误响应 |
| 看门狗 | 首次启动在发起 DMA 和 UART 之前启动看门狗，等待 64 个系统周期超时。一次同步重启清 CPU、桥、缓存和 DMA 状态，复位原因和存储数组保留。第二次启动通过固件检查原因，禁止重复复位。独立串行域只受外部复位，本轮不覆盖看门狗在传输中到期 |
| 外设 | 系统时钟域的发送队列经异步 FIFO 交给串口域，UART TX 每位保持 25 个串行域周期，8N1，500 kbaud。独立检查外部串行线的起止位、数据及帧数。GPIO 初始高阻、输出高、读回高再释放，外部下拉。保留错误接线和丢字节反例 |
| 器件 | 顶层 `R8Top` 使用 `sys_clk`、`io_clk`、`rst_n`、`gpio_i` 四个输入，以及 `uart_tx`、`gpio_o`、`gpio_oe`、`done`、`fault`、`wd_reset` 六个输出。目标包在 ULX3S ECP5-85F 外封装绑定分频与双向脚。确认资源与布线后时序，器件仿真另查串口、复位与管脚 |

### 需要提前处理的语言边界

[8c](stage-8c-rust.md) 允许通道在异步断言、同步释放的域上使用组合读、同步写的内部存储。普通 `read_now` 在该域也只需禁止复位期间写入，数组保留。先将该规则一致地应用于普通 RAM 和 ROM，保留注册读及直接异步复位拒绝。顶层 `@async` 输入先用本域 `sync_level` 采样，再送子实例。跨层直接传递异步引脚继续拒绝。

这些规则适用于任意单沿域和层次，不识别具体模块名。顶层组合源、命令寄存器和软重启优先级由工程定义。

## 复现

在仓库根运行。整机用 Python 标准库、Rust 默认构建和已归档的 [CODE 与 DATA](../experiments/r8/firmware/README.md)。完整复核还需要启用 LLVM 21 ORC 的构建，以确认不能执行这一设计的引擎确实拒绝了它。单跑默认解释器时去掉 `--orc` 及路径和 `--verify`。

```sh
cargo build --locked --release --target-dir target/r8
cargo build --locked --release --features llvm-orc --target-dir target/r8/orc
python3 -m experiments.r8.generate --out target/r8/project --mode handoff --div 25
python3 -m experiments.r8 --compiler target/r8/release/xumi --orc target/r8/orc/release/xumi --verify
python3 -m unittest discover -s experiments/r8 -t .
```

[生成器](../experiments/r8/generate.py)从 R7 和现有串口、同步队列工程导出源码，接入 [BoardIo](../examples/r8/BoardIo.xum) 与顶层。选 `--mode off` 关闭缓存。串行分频参数至少为 2，验收取 25。生成目录内的 `project.json` 固定源文件、镜像摘要、时钟频率和完整参数。独立复核每个产物时以该目录为工作目录，例如导出 SystemVerilog。

```sh
python3 - <<'PY'
import json
from pathlib import Path
from subprocess import run

work = Path("target/r8/project")
args = json.loads((work / "project.json").read_text())["args"]
run([Path("target/r8/release/xumi").resolve(), *args, "--emit", "sv", "-o", "R8Top.sv"],
    cwd=work, check=True)
PY
```

`--debug` 额外暴露退休、控制握手、物理写和存储扫描口。[整机测试](../experiments/r8/system.py)使用这份配置运行 `--events`，检查每个端口的位宽及已知性。硬件回放和器件配置均关闭调试端口。板级顶层只有四个输入、六个输出，双向 GPIO 的三态控制由目标封装实现。

## 整机结果

[实测归档](../experiments/r8/results.json)的 `firmware` 字段按系统上升沿前快照计数，`pins` 和 `uart` 字段按 20 ns 半系统周期计数，两者起点均为 0。每组 24,001 个外部观测、12,001 个系统沿前快照。另停钟扫描 256 次，同时取回 ROM 与 RAM 全部字。停钟组开始前还用 4 个输入事件打断第一次复位释放。

| 配置 | 结果存储退休的快照序号 | 至该点退休条数 | MMIO 笔数 | IRQ 入口 / MRET | UART 起始位样本序号 |
| --- | ---: | ---: | ---: | --- | --- |
| handoff | 4,791 | 628 | 45 | 754 / 891 | 9,385、10,385、11,385 |
| off | 3,041 | 621 | 44 | 565 / 645 | 5,977、6,977、7,977 |
| handoff，串行域移相且停钟 | 4,791 | 628 | 45 | 754 / 891 | 10,814、11,814、12,814 |

- **存储交接。** 通过[固件级审计](../experiments/r8/firmware/check.py)核对逐条退休、CSR、MMIO 和机器态中断。开启缓存时，DMA 启动前有 4 次源区物理写，关闭时为 1 次。重建所有写入字节，CPU 分别写 28、16 字节，DMA 均写 64 次，最后一次只更新最低字节。三组均与独立预期、保护字及逐字扫描一致。当前小容量 RAM 延迟低，缓存填充和维护增加了周期，不能从这组结果推断外存负载的性能。
- **控制和重启。** 看门狗启动沿装载 64，到期后拉高一个系统周期，在下次系统上升沿同步重启。[控制端口单测](../experiments/r8/peripheral.py)另跑 159 个系统周期，覆盖 AW 和 W 错开、B 被阻塞三拍、7 种错误写和 1 种错误读。第 29 拍启动、第 93 拍在原到期沿刷新，到第 157 拍才产生复位。暖复位保留原因位和数组内容，清系统侧控制状态。固件在首次 DMA 和串口入队前触发它。尚未覆盖传输中重启或脏缓存行的恢复。
- **两域交付。** 停钟组把外设时钟相位移动半个系统周期，在样本 8,400 至 10,799 维持低电平，少了 600 个外设上升沿。三个字节都在停钟期间入队，深度 4 的队列仍有空位。恢复后逐位检查起止位、每位 25 拍与字节顺序。正常组在样本 9,577 给出 `done`，第三帧直到 11,385 才开始。帧后还核对了 11,616 个半系统周期静默。
- **失败必须可见。** 两种缓存配置各翻转八个观测字段，全部在对应样本检出。另在独立 Verilog 回放中把 GPIO 输入固定低，第 687 号样本出现故障，串口无输出。接收侧屏蔽第二帧时软件仍报告成功，串口检查在第 11,585 号样本发现首差。见[引脚模型及复测命令](../experiments/r8/hardware/README.md)。

### 后续补测的写入判据

[在途重启实验](../experiments/reset_review/protocol.md)换用专门的 ROM。在关闭缓存的第 173 号系统沿前，`wr_fire=wd_reset=1`，`grant_addr=0x80004228`，`wr_data=0xca8a4a0a`。停钟扫描该字仍是 `0x3cc3a55a`。`wr_fire` 表示复位门控前的候选写。暖重启沿必须排除这次授权，外部同沿断言及释放期间也不写。原统计直接采信授权，会把取消的四个字节重复计入。[固件审计](../experiments/r8/firmware/audit.py)和[写入重建](../experiments/r8/system.py)现在共享实际写判据。原固件在任何 DMA 前重启，原档案无需修改。

## 构建、引擎与回归

[同一进程的八次请求](../experiments/r8/switch.py)包含六次完整重放，每次 24,257 个显式事件。第一次构建 20 个定义，相同请求不重建。关闭缓存只重建 `DmaSoc` 和 `R8Top`，再打开还要重建 `CacheLine` 和 `WordCache`。每次复核主钟、计时约束与事件期望。把发送反馈错接到接收域的 `valid` 触发 `E_CDC`，还原后仍能命中原计划。再将启动镜像的第一条指令从 `0x2437` 改为 `0x6f`，CLI 在从 1 编号的第 32 个事件报告 `insn` 首差。恢复镜像只重建 `BootRom`、`DmaSoc` 与顶层。隐式沿解释器和实际启用的 ORC 均因目标超出支持范围返回 `E_TARGET`。

[跨层复位回归](../tests/release_ports.rs)还暴露了两个独立问题。早期后端遇到复位断言与写沿同一事件，只读取尚未更新的释放链，会把 RAM 原值 42 改成 92。组合 ROM 也会错误要求首次有效沿前必须复位。`8627135` 固定两条失败测试，`104b97e` 修正四路写端门控和组合 ROM 调度。子模块寄存器使用父域传入的高有效复位，RAM 写入还直接检查原始复位极性。源映射在 `domains` 记录寄存器复位，在 `memories.<名称>.write.async_assertion` 记录原始断言引脚和极性。数字模型对同步采样结果的要求不能替代实物的输入建立保持和异步恢复移除检查。

修复后按 [8c Rust 命令](stage-8c-rust.md)运行，默认构建通过 286 项、启用 ORC 通过 305 项。两者的 5 项跳过测试另以 release 和 8b 导出数据全部跑通。格式检查、启用 ORC 的 Clippy 和 F17 四路命名回归也通过。外部硬件、器件映射与约束的证据分别见[四路引脚回放](../experiments/r8/hardware/README.md)和[板级流程](../experiments/r8/board/protocol.md)。新验收使用器件模型记录引脚行为。

## 完整配置的交叉核验

[跨归档单测](../experiments/r8/test_system.py)将调试工程、[外部引脚回放](../experiments/r8/hardware/results.json)、[最终源码映射](../experiments/r8/hardware/final-map.json)和[布线输入](../experiments/r8/board/mcu.json)关联起来。调试与非调试工程的 CODE 和 DATA 逐文件摘要一致。非调试版包含 20 个定义、含顶层共 23 个实例，三处 SystemVerilog 的 SHA-256 相同。修复写保护后又调整过子域的映射元数据，两个编译器版本的四份电路输出逐字节相同。复核用 `python3 -m experiments.r8.board --check`，R8 全目录离线测试共通过 33 项。

- 普通逻辑网表的四种输出在综合前后共回放 8 条轨迹，每条核对 24,001 组引脚，共 192,008 组。SV、Verilog、字级 RTLIL 的系统域与串行域各用 11,283、51 个触发器，直接门级 RTLIL 各用 11,275、51 个。修复后各路径增加 2 个组合门。另查 17 条复位连接和 8,224 个门级写使能，见[硬件记录](../experiments/r8/hardware/README.md)。
- [ECP5 器件流程](stage-r8-board.md)在相同的完整配置下使用 13,999 个 COMB、3,062 个 FF、514 个 RAMW 和 7 个 I/O。系统钟布局预估 24.87 MHz，实际布线后的同域最长路径 29.216 ns，在 25 MHz 下余 10.784 ns。串行域最长路径 5.721 ns，在 12.5 MHz 下余 74.279 ns。此处的器件资源与普通逻辑网表分别统计。跨域和外部引脚路径未做裕量签核。
- 封装模型和映射后网表都在 6,715 拍读出相同三个串行字节。第 33 阶段进一步核对模型覆盖、重启、串口、GPIO 驱动和释放。
