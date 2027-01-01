# 仅 TD 对照：一个 9 Kbit 块的初始内容有没有写入镜像

2027-01-01 · 基线 `9f16e7eb` · [已有传输检查](../../../docs/stage-197-frames.md) · [配置与存储反例](../../../docs/studies/pir-regressions.md)

## 初始判据

此前 36 份 TD 结果没有 ED 数据。另建一个**自有**设计，以 [UG301 v1.5 §18](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/技术文档/EG4/使用指南/8fh487dsjhwre78gion3q4/UG301_EAGLE%20Series%20FPGA%20Libraries%20Guide%20for%20HDL%20Designs.pdf) 的 `EG_LOGIC_BRAM`、`IMPLEMENT="9K"`、`MODE="SP"`、`INIT_FILE` 和 [TN308 v1.3 §3.1.3、§4.1.1](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/技术文档/EG4/技术笔记/hv7834hbf86r32q34/TN308_EG4%20内部块RAM用户指南.pdf) 的 512 × 18 单口和 dat 文件格式，保留完整输入与输出。不继承存在写极性争议的 32 Kbit 双口试验参数。只给时钟分配 P34 和 24 MHz 预算，其余由 TD 分配；不是可上板工程。

按下列顺序只改初始内容，不改逻辑、时钟、地址、单线程和种子 1。检查门级与布线后均只用一块 9 Kbit、零块 32 Kbit。只看 TD 成功退出不算通过。使用 `bitgen` 的普通未压缩输出，无其他操作。分开展示每条告警和漏初始化的影响。

| 输入 | 独立预期 |
| --- | --- |
| `sparse` | 0、1、510、511 号字分别只有位 0、8、9、17 置位，其余全零。四位必须分别可辨，不能丢失第九、第十八位或截断最后一字 |
| `dense` | 以固定的 32 位整数序列取满 512 个 18 位字。与稀疏稿区分；从**镜像**按独立声明的候选顺序还原后逐字核对，不能仅比置位数 |
| `zero` | 全部 512 字显式初始化为零。记录是否实际发块，绝不把缺块当作全零证明 |
| `none` | 只将参数置为 `NONE`，不提供文件。记录实际有无 ED，不将未指定初值推成硅上确定值 |
| `missing` | 保留文件引用但不挂载文件。必须能检出缺失；TD 即使仍然生成文件，也不能认定已加载 |
| `restore` | 恢复稀疏稿，主帧和初始化负载均应恢复；时间等注释行不参与比较 |

[Project Tang #7](https://github.com/mmicko/prjtang/pull/7) 为 TD 5.6.5 加入 ED 输出；旧写入流程读后再写会丢初始化，不能拿往返代替独立读回。按[该提议的原始说明](https://github.com/mmicko/prjtang/blob/ea17efdd105075a686df0dd9c3144986e2c52929/docs/architecture/bitstream_format.rst#L90-L114)，假设主帧后 15 字节零块与 F7 之间出现 ED，类型 0，块体含 4 字节前缀、1,152 字节数据、2 字节 CRC-16/UMTS 和 4 字节零；长度单位为位，校验从 ED 开始到数据末端。两项文件头校验应仍覆盖原有范围。逐项检查实物边界；保留不符，不复用旧版多出的 F5 命令。先尝试从负载首位按高位先发、字地址递增、每字 18 位高位在前读取；若不符，必须另找独立依据并验证，不能从内容相似断言位序。

在一次有非零负载的镜像内存副本上，删整块、改 ED 位长、改类型、翻首末负载位、改尾零，应分别定位到缺块、位长、类型、局部校验、填充。用另一份完整且校验正确的初值镜像核对稀疏预期也应失败。撤回后重验原件。核对所有报告仅用于自有初始化传输，不能证明真实存储位址、写入沿、静态时序、所有料号或原生实现通过。

只用获准的本机隔离 TD 例外；其他软件构建和测试仍走 Actions。原件只放入私有归档，所有读取与比较在断网、无实物设备的临时命名空间内进行。不能向公共仓库提交安装、授权、厂家日志或输出文件。

## 首个反例与追加核对

`bb9d9bb9` 的 `sparse` 在 `optimize_gate` 退出 1。原 dat 文件每行是五位十六进制数字，没有进制声明；TD 报 `SYN-2543` 按 BIN 读取，`SYN-8418` 指向行 510 的 `00200`。按 TN308 §4.1.1 换成指定 DEPTH、WIDTH、地址和数据进制均为 HEX 的 mif，所有值和向量不改。稠密图案仍以 73 为起点，先算 `s = (1664525 × s + 1013904223) mod 2³²`，再取高 18 位，重复 512 次。

[开源映射器](https://github.com/YosysHQ/yosys/blob/890d930490ade901aa9cd5f9406ac8a476d7964f/techlibs/anlogic/brams_map.v#L156-L218)把每 9 位的低 8 位放入 INIT、高位放入 INITP。额外验证第二个候选：一个字由两个高位在前的 9 位组构成，低组先传，高组后传。按此假设，组号 `q = 2×地址 + 位号/9 向下取整`，组内位 `r = 位号 mod 9`，载荷位置为 `9q + 8 − r`（首字节最高位为 0）。它来自 9 位物理分组假设，**不是**引用 PLL 的公式证明 RAM。另按 INIT、INITP 的公开关系独立重建网表声明后与输入逐字比对；未报告的字段不猜默认值。

## 引脚检查

`fed49e08` 的 `sparse` 在综合和布线后均报告单块 9 Kbit，`bitgen` 因缺少 47 个 I/O 的位置约束以 `BIT-8123` 拒绝。自动分配还把 addr[4] 接到 P8，并为多组引脚选了 LVCMOS25。根据 [DS301 v2.7.8 印刷页 12–14](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/技术文档/EG4/数据手册/DS301_EG4S20_Datasheet.pdf#page=16)，改为**仅用于离线器件对照**的完整引脚表，全为 LVCMOS33，避开 DONE、JTAG、配置和模式管脚。六个样本保持此表不变。该表不对应实际板级连接，不能下载到 YADAN。

## 单块位号标签复验预登记

`7c5e0367` 的第一组输出中四份带初值镜像均有一个 ED 数据块，全零也未省略。无初值不发 ED，缺文件在 `SYN-8142` 拒绝。整字高位先传与稀疏、稠密稿分别有 4 字、512 字不同；每字先低 9 位、组内高位在前这项假设两份均无差异。按同一硬件设置，另以新数据验证全部 9,216 个位置，而不是把稠密稿中值相同的位视为已经区分。

1. 只改 512×18 文件的内容。对逻辑地址 a、该字最低位起的位 b，令标签为 `1 + 18a + b`，范围 1…9,216；逻辑位号 0 的标签为 1，标签 0 专门表示从未置一。第 k 份文件中，每个位置只存标签的第 k 位，k = 0…13，共 14 份。
2. 先核对同一硬件：所有样本门级和布线后仍分别是一块 9 Kbit、两侧 18 位、`PDPW8K`，48 个引脚位置、方向和电平不变，主帧相同。ED 只有一块，必须在 15 字节间隔后、F7 前，块长字 `2450`、块前缀 `ed 00 00 04`、1,152 字节负载、从 ED 到负载末端的 CRC-16、四字节零。两种 CRC-32 与[原对照](../../../docs/stage-197-frames.md)相同范围。块号 4 仅限本次位置，不推断任意块号。
3. 在 14 份 ED 原始负载的相同串行位上重建一个 14 位标签，独立检查零、越界、重复和缺号。序号 p 从首字节 MSB 计起；预期标签为 `9 × floor(p/9) + 9 − (p mod 9)`。排除在等值位间交换、丢弃、全零补齐。对网表中的 INIT/INITP 也独立按公开分组恢复数据，不能拿网表替 ED。
4. 副本中把位置 8 改为标签 0、重复另一个号、写入 9,217、交换两个合法号。分别定位零、重复及缺失、越界和次序错误。不能用标签个数相等代替次序正确；恢复后首尾和总数都应相同。结论限于该型号、TD 构建、模式、绑定及本次位置，不承诺其他布局、上电状态或硬件行为。

## 在获准的 TD 对照机上复跑

见[实测和边界](../../../docs/stage-197-init.md)。依照[TD 对照运行要求](../../../docs/stage-197-td.md#一次只收一个样本)准备编译器根 `td`、授权目录 `license_dir` 和可用的单一逻辑核 `cpu`。本机使用 Linux x86-64、Python 3.14.4、TD 2026.2_SP1、bubblewrap、GNU time、timeout 和 taskset。只在已获准的私有环境运行，不把任何这些目录交给 CI。根目录使用新的私有父目录：

```sh
umask 077
mkdir -p .archives/through197/tdinit
run=$(mktemp -d .archives/through197/tdinit/ram.XXXXXXXX)
collect() {
  taskset -c "$cpu" python3 -B -m experiments.stage197.tdinit \
    --td-root "$td" --license-dir "$license_dir" "$@"
}
collect --out "$run/samples"
collect --labels --out "$run/planes"
taskset -c "$cpu" python3 -B -m experiments.stage197.tdinit.readback \
  --samples "$run/samples" --planes "$run/planes" --out "$run/replay"
```

- [六种对照和十四组标签](__main__.py)按种子 1 分别启动新的 TD。每次最多 180 秒，按[固定流程](flow.tcl)从本题 [RTL](sample.v) 生成网表和镜像；没有上传、下载到板或外部仿真。退出码 1 只在 `missing` 的特定缺文件诊断下可接受，不能靠采集器的总返回码下结论。
- [读取器](readback.py)另建隔离空间，只读本题原件，不挂载 TD 或许可。查看 `replay/report.json` 的 `samples`、`unique_labels`、`range`、`rejected`、`recovered`。失败时先查 `replay/diagnostics.log` 和相应样本的 `sample.json`、`td.log`。所有变体共用固定绑定、模式和这次实测块号；换器件或版次不能静默跳过检查。

## Xumi 与 TD 的同机逐字节对照

预登记于 `aa80d9e1`。原生[初始化报文](../../stage191/initialization/README.md)已在 [Actions 53197770395](https://github.com/DreamZora/xumi/actions/runs/53197770395) 独立核对 14 组位号、稀疏、稠密与显式零。追加本机隔离对照：保存该次 Actions 的程序与修订，实际生产不挂入任何 TD 结果。独立进程只读先前 19 份 TD 原件与本次自有输出。按块长度提取偏移 624,635 处完整报文，逐份比较非空的 18 × 1,164 = 20,952 字节。CRC 相等不替代字节比较。

- 逻辑位按字地址和字内低位编号，核对每个对应位置。对照题的所有输入均由公开规则产生，不由 TD 输出产生。
- 显式全零必须保留整个初始化块；缺初值的原生请求拒绝，TD 的 NONE 例没有该报文，不作为成功字节对。
- 把全零报文和稀疏报文错配，虽有各自正确校验，首差也应在块偏移 7（负载偏移 1，最高位）。恢复同输入逐字节一致。不能转用 TD 生成的主帧作为原生外围，该块不含地址选择的物理布线证据。

在已授权的 TD 对照机上用新的输出目录运行，`kit` 指向已核对受测提交的同次 Actions 解包目录：

```sh
python3 -B -m experiments.stage197.tdinit.compare --kit "$kit" \
  --samples "$run/samples" --planes "$run/planes" --out "$run/comparison"
```
