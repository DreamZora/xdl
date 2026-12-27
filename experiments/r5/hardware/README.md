# R5.3～R5.4　两种主干的整机回放与综合成本

## 复测

在仓库根运行。单测和归档复核需要 Python 3.10+。完整重放需要 Linux、GNU time、Yosys、Icarus Verilog 和默认 release 构建。

```sh
python3 -m unittest discover -s experiments/r5/hardware -t .
python3 -m experiments.r5.hardware --check
cargo build --locked --release --bin xdl
python3 -m experiments.r5.hardware --bus axi --profile poll --target rtlil
python3 -m experiments.r5.hardware --jobs 4 --json target/r5-hw.json --cost target/r5-cost.json
python3 -m experiments.r5.hardware --check target/r5-hw.json --compiler target/release/xdl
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
