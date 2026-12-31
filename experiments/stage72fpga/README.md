# 72 与 77 候选的双时钟 FPGA 验收

## 执行前约定

[交付清单](../../docs/release-checklist.md#同一候选的三份系统记录)要求两次各从候选包取得静态 `xumi`，分别用独立空目录重建。开发期间以普通 release 预跑，预跑不计交付结果。输入取仓库内 [R8](../../docs/stage-r8.md)、[33a](../../docs/stage-33a.md)、[33b](../../docs/stage-33b.md) 的生成器、源文件、封装、引脚表和独立判据。冻结下列范围。

- 用 Clang/LLD 重建 RV32I/Zicsr 固件，核对全部 256 字和独立 RAM 镜像。真实解释器按显式沿分别跑 handoff、关闭缓存、串行域移相停钟三组，系统钟 25 MHz、外设钟 12.5 MHz、UART 分频 25。各查 24,001 次观测和 256 字停钟扫描，末字节掩码、64 次 DMA 写、看门狗复位、GPIO 回送、三字节 52 38 0a 及帧后静默。缓存开关与改回、时钟域错接、镜像首差应符合原判据。
- 短测用控制目标的 159 个系统周期和独立固件。全量重建另跑 R8 普通双 RTL 和两级 RTLIL，各在综合前后独立核对引脚，外部 GPIO 卡低和接收端遮掉第二帧应检出。另查 ECP5 85F、CABGA381、速度 6、种子 41，主钟 25 MHz 和二分频生成钟。封装、映射、布线后适配三路各验 43,538 次采样，包含半帧复位、两次完整启动和 GPIO 卡低。未适配布线模型的黑盒、参数差异和进位原库失效保留为已知拒绝或差异，不计通过。
- HX1K TQ144 种子 41，23 个封装脚，系统和外设时钟分别驱动。外设单独布局布线并从新配置恢复，四视图各查 5,522 组，原模型冷启动和重导出差异另列。交换 94 与 95 脚预期首差在 17 S 的 94 脚，分频改 24 预期首差在 252 I 的 91 脚。两份故障也要实际重新布线和解包。器件时序只按实际约束逐同域最差路径计算，明确未覆盖路径。
- 记录实际候选、工具、固件、测试输入、单元、适配和原始日志。区分冷构建、热编辑、吞吐与各进程峰值。实际整机及局部外设分别报告，不推算更大规模或板级裕量，不计物理上板、模拟电气、跨域可靠性或 ECP5 位流回读。

## 从仓库根运行

```sh
. target/p38/env.sh
dist="$PWD/target/deliver/preview/dist"
work=$(mktemp -d)
python3 -m unittest discover -s experiments/stage72fpga -t .
python3 -m experiments.stage72fpga --compiler "$dist/kit/xumi" --report "$dist/report.json" --quick --out "$work/short"
python3 -m experiments.stage72fpga --compiler "$dist/kit/xumi" --report "$dist/report.json" \
    --ecp-root "$PWD/target/r8-tools/usr" --out "$work/full"
```

使用 77 候选时更新 `dist`。每次使用空目录。完整运行会重新跑短测。使用未打包程序可省略 `--report`，动态开发版另加 `--development`。无对应包的结果不能作为交付记录。`--sha256` 可再指定预期的程序摘要。

短测和全量均用 Linux x86-64、Python 3.11+、Git、GNU time、readelf、Clang 21、ld.lld-21、llvm-readelf 与 llvm-objcopy。完整运行再用 [ECP5](../../docs/stage-33a.md#复测) 和 [HX1K](../../docs/stage-33b.md#重放与独立重建) 的固定器件库、Yosys/ABC 0.52、Icarus/vvp 12、nextpnr 0.9-3、IceStorm、bwrap。上面的 `env.sh` 是当前机器的环境示例，见[器件工具](../../docs/stage-11.md#行为验证和重跑)。`--ecp-root` 提供 ECP5 工具和数据库前缀，`XUMI_ICE_ROOT` 提供 iCE40 数据库前缀。Yosys、Icarus、IceStorm、iCE40 的 nextpnr 与固件工具从 `PATH` 加载。工具缺失会失败。程序不从仓库猜测 `xumi` 的位置。

`invocation.json` 保留实际驱动源码摘要与运行目录的修订。交付物修订取自 `--report`，核对包摘要及归档内程序的字节。每个子任务的命令、退出状态、时间、内存、两路输出在输出根目录，文件名前缀为 `short`、`machine`、`hardware`、`ecp`、`ice`。同名子目录内可查固件、各工程、波形、原始失败、映射和路由。两份外部故障另起临时目录，保留在 `hardware/results.json` 的首差和完整波形摘要。顶层 `results.json` 仅在汇总检查全部通过后生成。

## 保存与独立核对

以新的目录归档静态包完整复测，离线只需后两条命令。

```sh
python3 -m experiments.stage72fpga.archive --from-run "$work/full" --archive "$work/evidence"
python3 -m experiments.stage72fpga.archive --archive experiments/stage72fpga/preview
python3 -m unittest discover -s experiments/stage72fpga -t .
```

[核对说明](../../docs/stage-72fpga.md)列出各条路径的支持边界。`raw.json.gz` 保留原始子报告、普通硬件和 ECP5 各一份完整相同的引脚观测、三份 HX1K 位流及解码轨迹、两份原始模型差异波形。归档前核对相同的视图。离线重新解析波形，不执行综合、布线或仿真。

## 预览与候选的对照

```sh
python3 -m experiments.stage72fpga.archive --archive experiments/stage72fpga/candidate \
    --against experiments/stage72fpga/preview
```

两份归档各自重新核验，再比较实际导出、工程与激励、固件、引脚轨迹、器件配置、原语与时序、故障首差。网表映射是否变动单列为 `netmap_changed`。时间和峰值保留在各自测量中。
