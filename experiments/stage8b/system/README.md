# 8b.4 原生存储整机

[NativeMcu 生成器](__init__.py)把 [BootRom](../../../examples/storage/mcu/BootRom.xdl) 与 [ScratchRam](../../../examples/storage/mcu/ScratchRam.xdl) 接到原 Mcu 的两路存储接口。CPU 的请求、ROM 取指数据、RAM 写入和响应都在 Xumi 内闭环。参考侧继续运行原系统模型，外设和第二主机的输入按原轨迹重放。逐拍比较在第一个偏差处停止，未检验新的外部输入序列。

## 复现

在仓库根执行。单测和归档复核只需 Python 3.10+。短测使用审阅过的机器字。

```sh
python3 -m unittest experiments.stage8b.system.test_system
python3 -m experiments.stage8b.system.report
cargo build --locked --release --bin xumi
python3 -m experiments.stage8b.system --only r4c/basic
```

若要保留工程并检查生成的 Xumi，在仓库根用以下脚本创建新的空目录。原工程的 `project.json` 保留给 Mcu，运行 NativeMcu 需使用 `case.args` 里的完整源文件和镜像绑定。

```sh
python3 - <<'PYTHON'
from pathlib import Path
from tempfile import mkdtemp
from experiments.stage8b.system import prepare
work = Path(mkdtemp(prefix="native-mcu-", dir="target")).resolve()
case = prepare(work, "r6a2", "irq")
print(work)
print(" ".join([str(Path("target/release/xumi").resolve()), *case.args, "--emit", "sv"]))
PYTHON
```

在所打印的目录下执行第二行命令即可查看 SV。复跑完整[解释器与端点报告](../../../docs/measurements/storage-system.json)需要[固件工具链](../mcu/README.md#复现)、Icarus、Yosys 和带 [LLVM ORC](../simulation/README.md) 的第二个二进制。加 `--build` 重新构建并审核 ELF。加 `--hardware` 对独立端点执行四种输出检查。整机综合和重放使用 [system_hw](../system_hw/README.md) 的单独入口。

```sh
cargo build --locked --release --bin xumi --features llvm-orc --target-dir target/8b-orc
python3 -m experiments.stage8b.system --build --hardware --orc target/8b-orc/release/xumi \
  --json target/8b-system.json --cost target/8b-edits.json
python3 -m experiments.stage8b.system.report --json target/8b-system.json
diff -u docs/measurements/storage-system.json target/8b-system.json
```

归档与硬件回放使用同一份默认二进制，编译器源码对应 `a3907c7`。合入 `412fc5d` 与 `29e324b` 后重新构建默认与 LLVM 版并完整重跑以上命令，解释器与端点报告仅 `tools.compiler_sha256` 和 `tools.orc_sha256` 改变。速度读数独立保存，不参与归档差异检查。

同一次构建的两份整机报告可交叉检查。两个入口复用的程序、所有向量、整块 RAM 末态摘要必须相同。再对照 IRQ 与轮询两版程序在命令行和常驻会话产生的 SV、Verilog 字节摘要。

```sh
python3 -m experiments.stage8b.system.report --hardware docs/measurements/storage-system-hw.json
```

## 判据和边界

- 每次生成都核对原工程清单、各源文件、软件地址宏、固件和参考向量。内存窗口、引脚和拍号沿用 [8b.1](../mcu/README.md#输入与判据)。顶层的 `s0_*`、`s1_*` 请求及应答都是输出。检查所有沿后值和除上电首拍以外的沿前值，再从实测信号重建五路 AXI 传输、APB 副作用、指令提交、外设和中断观察，核对原两份报告。
- 两个端点只覆盖该互联的单笔契约。每次只发一个读或一对同拍的 AW 和 W，应答固定在下一拍接受。无拆分写、延迟应答或反压保证。地址按字节计，地址低两位必须为零，高位匹配各自的 1 KiB 窗口。错误访问返回 SLVERR，ROM 写和非法地址写均无副作用。
- 冻结固件结束拍后，保持外部输入，置同步复位并逐拍设置 `scan_addr`。两块存储各复用唯一的组合读口，全部 256 个位置在复位沿前后都要相同。完整比较 ROM 和 RAM 的各 1,024 字节，同时检查所有写事务，防止漏写零值或改写保护区被最终状态掩盖。扫描逻辑计入硬件，不计入固件拍数。
- 在 IR 和映射里查两块 256 × 32 存储的初值、地址宽度、读模式和 RAM 掩码。10 ns 根时钟约束检查所有子实例的连接和同步高有效复位。这里只执行逻辑层的时钟检查，`sta=not_run`。显式 ORC 请求必须在输出首个样本前报 `E_TARGET`，不计作 JIT 仿真。

| 原配置 | 固件拍数 | 附加扫描拍数 | 取指 | RAM 读 | RAM 写 | 第二主机错误 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| R4c 六组 | 8,233 | 1,536 | 642 | 7 | 13 | 21 |
| R6a.2 四组 | 6,926 | 1,024 | 652 | 0 | 48 | 0 |

[独立端点序列](endpoints.py)各 102 拍，另用非零镜像和全部 16 种字节选通。写末字时将每个旧字节取反，写后复位再读回，另验首字、越界、未对齐、ROM 拒写和复位同拍写入。解释器检查与 SV、Verilog、RTLIL、通用门级各自综合前后重放分开计数。

## 迭代检查

[常驻会话](edits.py)在同一套 R6a.2 源文件上连续执行八步。先启动 IRQ，再重复，切换轮询程序并还原。随后修改 RAM 最后一个保护字，故意破坏第 256 行，修复，再恢复全零镜像。仅单独的编辑用例允许非零保护字。每步与新进程逐字节比较双 RTL 和完整仿真响应，失败时比较诊断。有效镜像变更必须使旧映射失效，重建范围只含对应存储和顶层。坏行要同时指向镜像文件和 Xumi 声明，修复至上一个合法版本应复用仿真计划。

单次 `--cost` 只记录每步从写入两个镜像至读完响应的纳秒数。冷路径包括进程启动，暖路径保持同一进程，两者交替先后。计时排除向量生成、响应解码和进程退出。机器并发负载可能影响结果，不据此推断加速比。
