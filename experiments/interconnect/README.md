# R4b 单时钟 AXI4-Lite 互连

沿用 [R4a 的端口与复位](../axi_lite/README.md#端口和边界)，执行[系统计划](../../docs/rv32-plan.md#分步交付)的 R4b 和[规模计划](../../docs/scale-plan.md)的 S 档。此处的历史工程生成器从 [Alpha 1 输入](../example_history.py)重建端口和拓扑。使用开发版请看[原生展开与仿真示例](../../examples/interconnect/README.md)。每个配置都应能重建地址表、C 头文件和完整 Xumi 工程。测试预期独立手写。

## 交付前固定的配置和判据

| 配置 | 源与目标 | 必须观察到的行为 |
| --- | --- | --- |
| single | 一个主机，s0 为 0x1000 起 16 字节 | 独立 AW/W 与 AR，读写可同时排队，未映射读写在内部返回 DECERR |
| dual、fixed | 两个主机。s0 ROM 从 0x80000000 起，s1 RAM 从 0x80000100 起，各 256 字节。s2 外设从 0x1000 起 16 字节 | 同址争用、目标背压、上游响应阻塞、SLVERR、复位。两种优先策略产生不同次序 |
| moved | dual 的 s2 移到 0x2000 | 旧地址失败、新地址成功。再切回 dual 要恢复译码、诊断和映射 |
| cpu | dual 的 m0 接未修改的 CoreAxi，m1 接外部测试主机 | 独立行为 ROM、RAM 和 MMIO。核对软件提交、访问、字节掩码、读清零和错误归属。测试主机不能改写指令 |
| banks47～49 | 每个窗口 16 字节，从 0x1000 连续分配，独立的 Bank 与 AxiDevice | 2 个输入队列、1 个仲裁、1 个互连和每窗口 2 个实例。以 98、100、102 条展开子路径夹住 S 目标。逐个写入区分相邻窗口的值并读回 |

窗口按完整 32 位字节地址作左闭右开比较，不在互连里对齐或改写。配置要拒绝重叠、溢出和重复名称。交换等宽输入、错送回复、吞错和错误优先级均须有反例。未映射访问不发给任何外设。未完的半笔写不占下游。

## 时序和等待

每主机一个 AR 槽、一个 AW 槽和一个 W 槽，空槽独立就绪。完整读、完整写各可缓冲一笔，同方向响应交付前保留原槽。只在总线空闲沿按沿前槽内容仲裁。主机内读写初次打平先读，每次授权转为偏好另一方向。主机间默认轮询，复位后先偏好 m0，每次授权转为偏好另一主机。fixed 在同时就绪时总选 m0。

全局串行服务。授权沿锁住主机、方向、目标和负载，下拍起发 AR 或独立的 AW 与 W。向目标发完才开始接响应，收到后下一拍起只对原主机交付，直到其握手后才允许下次仲裁。未命中在授权沿生成错误响应。同步复位同时清空所有槽和在途事务。信号稳定和响应归属检查不设超时前提。

持续争用测试给出额外的进展假设。下游接齐请求、返回响应、上游接收响应各最多用 3 拍，连续授权间隔至多 10 拍。轮询时持续符合资格的主机最多被另一主机越过一次。同主机另一方向也在等待时，M 个主机下每个完整请求从最后一拍入槽到获授权保守上界为 2 × M × 10 拍。固定优先级不承诺低优先级的等待上界。该上界不适用于无限背压、尚未配齐的写或复位取消的请求。

范围限一个系统钟，行为存储和可综合的寄存器从端。真实 DMA、APB、原生内存、多笔并发下发、跨时钟和器件 STA 留给后续阶段。

## 从仓库根复测

短测需要 Python 3.10+ 和默认 Rust 版。生成器用 Python 标准库，输出工程不依赖 Python 运行时。`--quick` 在每种配置第一次向上游交付响应后结束，只做 Xumi 仿真和源映射检查。`--only cpu` 等选项可单测一种配置。

```sh
cargo build --release --locked
python3 -m unittest discover -s experiments/interconnect -t .
python3 -m experiments.interconnect --compiler target/release/xumi --quick
```

要检查生成结果，可以把 `dual` 换成 `single`、`fixed` 或 `moved`。四种裸互连的编译命令相同。其他顶层的库按 `project.json` 中的 `libraries` 分别传 `--lib 模块名.xum`。输出目录必须为空，避免混用不同配置的源文件。

```sh
work=$(mktemp -d)
python3 -m experiments.interconnect.generate dual "$work"
cat "$work/addresses.h"
target/release/xumi "$work/Fabric.xum" --lib "$work/AxiInbox.xum" \
    --lib "$work/BusGrant.xum" --emit sv > "$work/Fabric.sv"
```

完整验收用 Linux x86-64、Icarus、Yosys、GNU time 和 [LLVM 21](../stage7d/README.md#7d3-进程内-orc)。沿用 R4a 的独立 ORC 构建目录。两个接受 `--orc` 的命令都可去掉该选项，此时报告只有解释器路径参与 Xumi 仿真。功能报告可在相同工具和二进制下逐字节比较，耗时和内存每次独立记录。

```sh
cargo build --release --locked --features llvm-orc --target-dir target/r4a-orc
python3 -m experiments.interconnect --compiler target/release/xumi \
    --orc target/r4a-orc/release/xumi --json target/rv32-r4b.json
cmp docs/measurements/rv32-r4b.json target/rv32-r4b.json
python3 -m experiments.interconnect.measure --compiler target/release/xumi \
    --orc target/r4a-orc/release/xumi --json target/s-r4b.json
python3 -m experiments.interconnect.edits --compiler target/release/xumi \
    --steps 1000 --json target/s-edits.json
```

## 怎样判断结果

- [生成器](generate.py)从配置生成普通 Xumi 文件，`Fabric.xum` 的状态机保留在[当时的模板](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/interconnect/Fabric.xdl.in)。[仲裁器](../../examples/interconnect/BusGrant.xum)和[独立队列](../../examples/interconnect/AxiInbox.xum)由 Xumi 表达。默认错误端是互连内部的本地响应逻辑。互连只负责窗口译码，读写权限由目标实现。`moved` 只迁移裸互连窗口，没有迁移 CoreAxi 和读清地址。
- [总线激励](traffic.py)独立指定输入采样点、目标、请求和预期顺序，[事务模型](model.py)给出全部引脚的沿前、沿后值。另一套[协议检查](../axi_lite/protocol.py)从实际记录重建各端口事件。在首次复位后开始检查沿前信号，复位沿不交付。等待统计从完整请求入槽到授权，只使用持续争用段。
- [CPU 联调](cpu.py)复用 R4a 的三份指令和提交表。激励由参考握手生成，复查时从仿真轨迹重新计算目标日志、应答归属、提交、错误与最终字节。ROM/RAM 在仿真边界外。独立测试主机同样访问 ROM、RAM、外设和未映射地址。
- [S 档](banks.py)由两个外部主机驱动真实的 Xumi 互连和[寄存器组](../../examples/interconnect/Bank.xum)，使用完整地址选择端点，低四位转为设备内偏移。所有端点写满后才读。交错掩码、向读清地址写入、清除偶数端点，再核对每个保留值。
- [逐拍重放](replay.py)核对工程清单、固件头文件、实际层次、映射和独立引脚表。两种 RTL 各自单独解析后加载测试台，再分别展平综合、检查外部 AXI 端口间组合路径并重放。CPU 内部 m0 监视信号全部为输出，只参与行为与接线核对。裸互连覆盖全部主从接口。
- [故障注入](faults.py)临时改写 Xumi，保留原始预期。两个引擎和两种 RTL 都必须在指定拍和引脚看到指定错误值。每次验证旧映射被拒绝，恢复原文件后重新接受。五个接线变异还必须凭实例名和字段名定位。
- [规模统计](measure.py)独立枚举路径和检查主时钟绑定，记录每种产物的新进程成本、完整重放和常驻重放。[连续编辑](edits.py)先跨配置切换，再于 S 档重放确定性的十步编辑。短跑可用 `--steps 10`。按完整文件内容和请求缓存干净构建结果，逐次核对热构建的产物、轨迹或诊断。
