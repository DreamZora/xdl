# R5.3～R5.4　两种主干的整机回放与综合成本

## 复测

在仓库根运行。单测和归档复核需要 Python 3.10+。完整重放需要 Linux、GNU time、Yosys、Icarus Verilog 和默认 release 构建。

```sh
python3 -m unittest discover -s experiments/r5/hardware -t .
python3 -m experiments.r5.hardware --check
cargo build --locked --release --bin xumi
python3 -m experiments.r5.hardware --bus axi --profile poll --target rtlil
python3 -m experiments.r5.hardware --jobs 4 --json target/r5-hw.json --cost target/r5-cost.json
python3 -m experiments.r5.hardware --check target/r5-hw.json --compiler target/release/xumi
```

- `--bus` 选原主干 `axi`、AHB 寄存返回 `ahb` 或 AHB 成功响应直通 `fast`，`--profile` 选 `poll` 或 `irq`，`--target` 选 `sv`、`v`、`rtlil` 或 `gates`。省略时覆盖所有组合。每项使用独立临时目录，默认按顺序运行。
- `--check` 默认读本目录的 `results.json`，拒绝缺项。重新生成三种配置的逐拍预期，复核输入摘要、硬件结构与统计。加 `--compiler` 重新导出 24 份文件核对字节数与 SHA-256。两种检查均省略综合和硬件回放。复测实际电路使用上方 `--jobs` 命令。
- `--cost` 另存单次导出、综合读回、两次 Icarus 编译与重放的用时，导出和综合还记峰值 RSS。它们受并发度影响，只用于定位运行开销。

## 保持哪些条件相同

按[换总线合同](../contract.md)固定核、存储、设备与两份原程序。AXI 轮询与中断均重建，要求逐拍输入、输出物摘要、读回结构和综合单元数与[原整机归档](../../../docs/measurements/storage-system-hw.json)一致。AHB 以叶端响应寄存版作为主对照，另测成功响应直通。三种配置分别按本地拍号检查全部输出，保留每次 PENDING 读取和指令提交。跨总线事件顺序由[协议比较器](../__init__.py)检查。

每种硬件沿用 [8b.4 整机流程](../../stage8b/system_hw/README.md)。先检查原始层次、叶端接线、中断源和初值，再以 `synth -flatten -noabc` 独立综合。用 Icarus 重放每个原始输出及其综合网表，两个直接输出仅在回放时由 Yosys 转为 Verilog。比较每个有效时钟沿两侧的全部输出，跳过首次复位前的未定义观察。每次执行之后在复位下另扫 256 拍，核对每个 ROM 和 RAM 字及保护区。

## 如何读成本

统计实际回放的同一份综合网表。单元总数为组合门数加触发器数，排除 `$scopeinfo`。每个单比特通用门计一级，连线计零级，寄存器截断路径。复用[组合逻辑深度检查](../../round2/enable/check.py)后，从顶层输出或触发器输入沿驱动关系找回一条同深度的路径，记录端点和沿途各类门数量。路径包含同步控制输入，排除时钟引脚。并列最长路径只保留一条，端点使用综合网表可见别名。

逻辑级数没有考虑门延迟、布线和扇出，不能换算成频率或 STA 裕量。原 AXI 工程仍含空闲第二主机、仲裁与缓冲。AHB 主干采用单主机，公开观察点也不同。资源差异限于这三份整机实现，不能据此给两种总线协议排名。

## 本轮复测

[完整结果](results.json)使用 release 编译器、Yosys 0.52 和 Icarus 12.0。每种配置分别执行两份程序，四种输出各验综合前后。24 份硬件、48 次回放共检查 74,264 拍固件和 12,288 拍扫描。复核时重新导出的 24 份文件字节数与 SHA-256 全部匹配。

| 主干与返回方式 | 轮询执行拍 | 中断执行拍 | 各程序读取 PENDING 的顺序 | 轮询 / 中断提交 |
| --- | ---: | ---: | --- | --- |
| AXI4-Lite | 1,702 | 1,761 | 2、3、0 | 160 / 166 |
| AHB 寄存 | 1,509 | 1,562 | 2、3、0 | 160 / 166 |
| AHB 直通 | 1,351 | 1,398 | 2、2、3、0 | 164 / 170 |

寄存返回与 AXI 主对照各减少 193、199 拍，恰好各为每次传输一拍。直通时两份程序都多一次轮询和四条提交，保留这次分支变化，不能把直通与原程序的拍数差全部归给总线。

下表取轮询程序。换用中断程序时，同主干同格式下均增加两个组合门，触发器数和最长级数不变。两种 RTL 分开执行，三项计数相同。

| 主干 | 格式 | 组合门 | 触发器 | 最长组合级数 |
| --- | --- | ---: | ---: | ---: |
| AXI4-Lite | SV、V | 20,598 | 10,609 | 74 |
| AXI4-Lite | RTLIL | 20,586 | 10,602 | 74 |
| AXI4-Lite | gates | 19,597 | 10,602 | 90 |
| AHB 寄存 | SV、V | 20,332 | 10,348 | 76 |
| AHB 寄存 | RTLIL | 20,296 | 10,339 | 73 |
| AHB 寄存 | gates | 19,421 | 10,339 | 89 |
| AHB 直通 | SV、V | 20,360 | 10,315 | 76 |
| AHB 直通 | RTLIL | 20,324 | 10,306 | 73 |
| AHB 直通 | gates | 19,449 | 10,306 | 89 |

全部记录的最长路径从 `board.soc.core.cpu.size[1].Q` 到同层的桥控制。AXI 终点是 `bridge.rejected.D`。AHB 两版均为双 RTL 的 `bridge.held.D` 或两种直出的 `bridge.phase[1].D`。这解释了响应直通后整机最长级数可以保持不变。

### 额外的结构对照

```sh
python3 -m experiments.r5.hardware.probe --compiler target/release/xumi --jobs 3
```

[对照脚本](probe.py)使用同一轮询工程，核验实际导出摘要，在原 Verilog、字级 RTLIL 和 Verilog 关闭状态机优化三种条件下重新综合。按触发器 Q 的位号核对具名状态，附加的 `-nofsm` 只查结构。

默认 Verilog 综合时，APB 桥和核的 `phase` 各占 4、8 位，AHB 主桥的 `phase` 另占 4 位。关闭状态机优化后分别变为 2、3、2 位，解释了 AXI 多 7 个、AHB 多 9 个触发器的差异。关闭后总触发器数和最长级数均与字级 RTLIL 一致。

### 回归案例　直通仍保留一个数据字

旧设计见 `ae05e9e` 的 [AhbFabric 模板](../../../examples/ahb/AhbFabric.xum.in)和 `fc1472b` 的[整机生成器](../generate.py)。原始结果归档在 `c422924`，结构对照见 `03e44ca`。可用以下命令取回首版证据。

```sh
git show ae05e9e:examples/ahb/AhbFabric.xdl.in
git show c422924:experiments/r5/hardware/results.json > target/r5-before.json
```

旧设计直通时 `bypass` 等于 `success`，因此 `success & !writing & !bypass` 在已知输入下恒假。但相同的 `synth -flatten -noabc` 只消除了 `buffered` 这一位，`board.soc.fabric.value` 的 32 位仍在。旧版直通比寄存返回少 1 个触发器，多 32 个组合门。

`5d774c1` 在生成时显式选择寄存返回的使能常量。重新检查 24 份输出，全部配置的输入、沿前沿后预期、提交次数、PENDING 读值、完整 ROM 和最终 RAM 一致。两种固件及四种格式均验证了直通的响应数据和标志完全消失。AXI 的 8 份产物摘要全部不变，AHB 的 16 份产物摘要随源码改变。寄存返回的单元数不变，直通比旧直通少 32 个触发器和 4 个组合门，各配置的最长级数均不变。与同版寄存返回相比，直通少 33 个触发器、多 28 个组合门。

回归检查既沿具名信号追踪触发器 Q 端，又检查直通总触发器数比寄存返回恰好少 33 个，以防更名或别名掩盖残留状态。离线反例覆盖标志消失但数据字仍在的旧故障。
