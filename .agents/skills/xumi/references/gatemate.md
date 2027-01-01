# GateMate CCGM1A1：原生实现与独立核验

从 Xumi 仓库根开始，`DATA_ROOT` 指向已准备好的器件数据根，`x` 是独立可执行文件。运行下面两条命令时不用安装其他工具。

```sh
case_dir=experiments/stage181
device="$DATA_ROOT/ccgm1a1-fbga324"
out=$(mktemp -d)
"$x" implement "$case_dir/pulse_count.toml" --device-data "$device" \
    --pins "$case_dir/native/pulse_count.pins.json" --seed 1 --out "$out/counter"
"$x" implement "$case_dir/masked_bank.toml" --device-data "$device" \
    --pins "$case_dir/native/masked_bank.pins.json" --seed 1 --out "$out/ram"
```

- 设备目录只提供 `device.json`、`switches.bin`；引脚表用 `"part":"ccgm1a1","package":"fbga324"` 和 `pins` 对象。时钟可用 `"clk":"IO_SB_A8"`，每个总线位单独绑定，如 `"q[0]":"IO_EB_B1"`。
- 核对 `report.json` 的 `implementation=native`、器件、种子、引脚和资源。原生 `image.bit` 由程序直接生成，`circuit.json` 和 `layout.json` 用于复核实际网表与布线。不要用这些解释镜像的行为，也不要把生成成功当作时序达标。
- 在独立参考环境执行 `bash experiments/stage181/native/check.sh "$x" "$DATA_ROOT" "$out/native"`，检查计数器 24 拍和掩码存储 4,125 拍。切换引脚、改变步长或初始化后，须由旧判据检出、恢复后复验。实板行为未测。

## 另跑外部参考链

独立核对 Xumi 工程在 GateMate 上的行为时使用这个包。它调用已审阅的第三方综合、布线、打包和仿真程序。**它不读取或证明原生生产的镜像。** 原生结果须另取实际输出字节核对。

用 `gatemate.ccgm1a1:route`，通过 `--extension` 显式传入包目录，先看 `xumi physical plan` 列出的每一步和缺项。核对 CCGM1A1、FBGA324、10 MHz，再用相同参数调用 `xumi physical crosscheck`，另加 `--trust --out 新目录`。变更工具、模型或工程后不能继续使用旧结果；在原调用上加 `--check` 验证原件和重建内容。

- 目标板级时钟：`timing for pulse_count { clock clk = 10MHz }`。CCF 逐脚指定，例如 `Pin_in "clk" Loc = "IO_SB_A8";`；输出向量按位列出，如 `Pin_out "q[0]" Loc = "IO_EB_B1";`。
- 参考测试台模块名为 `bench`，顶层模块名取工程设计名。按输入与约定延迟计算预期，逐沿用 `!==` 拒绝错误或未知值。首错调用 `$fatal(1, ...)`；完整检查后输出单行 `PASS samples=...`。测引脚时，对照映射后的真实 GPIO 坐标，而不是只查 CCF 文件存在。
- 同步存储样例在 `re & !we` 时读，写入和暂停都保持读口；同步复位禁止当拍写入，不擦除存储。保持与同址读旧语义不同，禁止为映射到硬 RAM 改写原协议。ECC 模式没有完整物理模型。
- 核对 `physical.json` 中 `execution=external_only`、`observed.restoration.scope=configuration` 和三份回放结果。重打包相同只验证字节；这里的配置回放借用原布线图，不是独立恢复互连。时钟建立估计不覆盖保持、外部 I/O 或实板。

仓库内的 `docs/stage-181.md` 包含完整命令。公开样例在 `experiments/stage181/`；两份独立测试台分别要求 `PASS samples=24` 和 `PASS samples=4125`。
