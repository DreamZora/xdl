# N5　真实工程对照预登记

按[第二个上游的验收条件](../../docs/npu-plan.md#第二轮怎样使用真实卷积工程)固定 [nvdla/hw](https://github.com/nvdla/hw/tree/1a65f1f5b48268accaa47c95f95c2601918be095) 的 `master` 修订 `1a65f1f5b48268accaa47c95f95c2601918be095`。只跑 [nv_small](https://github.com/nvdla/hw/blob/1a65f1f5b48268accaa47c95f95c2601918be095/spec/defs/nv_small.spec) 的原始 `dc_24x33x55_5x5x55x25_int8_0`，不用其他配置同名文件。输入、生成逻辑、工具与运行输出仅存于本地 `target/n5`。上游原始文件及派生物不随本仓库分发。

- [NVIDIA Open NVDLA License and Agreement v1.0](https://github.com/nvdla/hw/blob/1a65f1f5b48268accaa47c95f95c2601918be095/LICENSE) 第 1～4 节定义覆盖范围、授权和再分发要求。使用前核对协议全文，分发覆盖材料须随附协议、标示修改并保留相应声明。第三方依赖另核许可。此处以独立工具在外部目录构建，不取受限 DesignWare、VCS 或商业模型。
- [官方验证指南](https://nvdla.org/hw/v2/verif_guide.html)给出该用例的 nvdla_utb 调用。[环境指南](https://nvdla.org/hw/v2/environment_setup_guide.html)说明无 DesignWare 的生成选项。优先采用同修订自带的 Verilator 路径，分开记录 UVM、C 模型、原始 RTL、适配与替代项。生成失败、工具退出、超时均不能记为功能通过。
- 使用配置中的实际写寄存器序列、特征和权重字节。固定 8×8 原子 MAC、32 个缓冲银行、8 字节原子、64 位主存口。完成以 SDP 中断及原始 `0x80000000` 起 `0x6000` 字节 CRC `0x3d870ff3` 为判据。留存地址、握手、有效数据、响应和完成的拍级轨迹，独立核对输出与输入保护区。
- 先锁定未经替换的上游路径，按实际模块接口捕获激励与结果，再试分段 Xumi 复测或替换。用地址、掩码及末通道反例核对首差与漏检。逐项报告是否在整机重新接入。未覆盖模块和工具留空，不以独立片段或缩小阵列签收整条路径。

## 复测

本轮重放使用 [`612db20c` 的冻结输入](../example_history.py)，保留原始层次、行号与注错位置；需本地 Git 历史含该提交。使用当前编译器直接运行新版电路，见 [N5 示例](../../examples/n5/README.md)。

[阶段记录](../../docs/stage-n5.md)给出分段结果、首差和边界。[独立模型](reference/README.md)说明布局与舍入，[存储及游标](storage/README.md)单列事件和未知位。只核对归档用 Python 3.10 以上标准库，无需下载。

```sh
python3 -m unittest discover -s experiments/n5 -t .
```

全量使用 Linux x86-64、GNU Make、GCC、G++、Clang/Clang++ 21.1.8、JDK 21、Perl 与 XML::Parser、Python 3.14.4。确认上游协议及工具来源后，在仓库根运行。可选脚本 [local.sh](local.sh)用 curl 下载固定源码、Debian Verilator 5.048-1 及 Ubuntu 的 XML::Simple、YAML 和 Capture::Tiny，逐件核对 SHA-256，使用 dpkg-deb 解包到 `target/n5/tools`，不安装系统包。已有工具时只需按脚本中的 URL 及摘要提供 `target/n5/hw.tgz`。上游使用 `python`，确保其为 Python 3。多份构建、日志和向量共需数 GiB 空间。

```sh
sh experiments/n5/local.sh
cargo build --locked --release
python3 -m experiments.n5.build --prepare
python3 -m experiments.n5.build --jobs 6 plain fpga_plain obs joined fpga fpga_joined extended fetched
python3 -m experiments.n5.audit > target/n5/results.json
python3 -m experiments.n5.reference --joined --json target/n5/reference.json
python3 -m experiments.n5.inputs > target/n5/inputs.json
cmp experiments/n5/reference/results.json target/n5/reference.json
cmp experiments/n5/inputs.json target/n5/inputs.json
```

首次 `--prepare` 需要尚未解压的源码目录。二次复测保留生成树，直接给出单个或多个构建名。脚本先读同修订的 LICENSE、spec、配置与两个输入的摘要，再检查由上游解析器生成的 215622 字节 `trace.bin`。每次构建生成 `*-gen.log`、`*-cc.log`、`*.log` 和 `*-time.json`。构建命令允许已完成且 CRC 失败的实验，最终判定必须执行 [audit.py](audit.py)。通过表示同时复现负例和正例。比较 [results.json](results.json) 时先对照工具和编译器摘要，再逐项核对 SV、日志、事务和数值。

- `plain` 保持上游的 C++ 和 Verilog 源码。生成树中 Makefile 使用默认 `NV_USE_DESIGNWARE=1`，实际 Verilator 文件列表显式定义 `DESIGNWARE_NOEXIST` 和 `SYNTHESIS`，未加载商业库。上游文件列表缺少部分 RAM 模型和 FIFO，补 `-I.../vmod/rams/model`、`-v .../vmod/fifos/*.v` 及 `--no-timing`。保留 Verilator 警告。未跑 VCS、UVM、SystemC、商业综合或布局布线。
- `fpga_plain` 只优先加载同修订的 `vmod/rams/fpga/model/nv_ram_rws_16x272.v`。这个名字描述仿真模型来源，没有运行物理 FPGA。
- `obs` 和 `fpga` 在各自原版上增加观测。[overlay.py](overlay.py)生成单独目录的临时文件。C++ 观测副本按元素宽度限制空闲数据填充，在队列弹出或删除前保存写事务和同步点值。该用例只发单拍请求。剔除 `N5` 观测行后，要求日志与各自未修补驱动逐字节相同。多拍请求需要独立验证。
- `joined` 和 `fpga_joined` 在对应观测版实接 [四个片段](../../examples/n5)。`extended` 以 Xumi 接替 64 个 CBUF RAM、一个 CACC RAM、读选择和权重游标。`fetched` 再接入两种主存地址发生器和特征读调度。最后两版直接用 Xumi 的部分和存储，均不依赖 FPGA 宏。核对 Verilator 读入清单，并比较完整日志。
- [inputs.py](inputs.py)复用 `fetched` 可执行文件，将三个不同特征副本分别装入独立目录。保持原写寄存器序列、权重、CRC 目标及拍数。每组再次用软件卷积和传输地址表核对，不回写原始文件。

## 片段复测

另需 LLVM 21 共享库、Yosys 0.52、Icarus 12。以下显式指定二进制，默认路径沿用 N4a。完整激励来自 `fpga.log`，必须先有该正例。原测整机和片段的默认二进制摘要不同，十份生成的 SystemVerilog 均逐字节相同。

```sh
LLVM_CONFIG=llvm-config-21 cargo build --locked --release --features llvm-orc --target-dir target/n5/orc
python3 -m experiments.n5.units --compiler target/release/xumi --orc target/n5/orc/release/xumi
(
    ulimit -s 131072
    python3 -m experiments.n5.storage --compiler target/release/xumi --orc target/n5/orc/release/xumi \
        --jobs 4 --json target/n5/storage.json
)
```

[组合片段](units.py)将 `target/n5/units/results.json` 与 [units.json](units.json)按模块核对。输入、期望、上游拍号和实例仅存本地。四个组合片段逐有效事件重放，双写端口每个有效地址取命中和未命中相邻银行各一次。其余三个组合片段用独立边界样本，真实事务另在整机逐拍核对。两引擎均须报告同一源码故障首差。硬件取首末、首差和等间距样本，Verilog-2001 与 SystemVerilog 直接仿真，两份 RTLIL 先由 Yosys 转出 Verilog，另分别重放 `synth -flatten -noabc` 结果。仅存储和游标的故障版本也跑四路硬件。
