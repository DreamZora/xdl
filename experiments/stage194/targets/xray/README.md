# 外部 X-Ray 能否直接读回 Xumi 写出的十份传输

2027-01-02 UTC · 第 194 阶段公开回归 · 起点 `2aeb7983`。核对范围是 XC7A35T-CPG236-1 的未压缩传输与[三个已验片内窗口](../xc7-combined-check.md)。外部工具仅读最终字节，不能给 Xumi 补报文或预制外围。传输不含启动序列，不可烧写；本项不能证明板卡、电气或时序签核。

## 预登记：先区分三个不等价的结果

1. **料号和帧数。** [X-Ray #2573](https://github.com/f4pga/prjxray/issues/2573) 报告 `xc7frames2bit` 给错料号可能成功退出但多写帧；[另一分支的修复 #27](https://github.com/openXC7/prjxray/pull/27) 检查非法帧地址。这里不用其生成器。用 [c9f02d85 的读取器](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/tools/bitread.cc#L70-L104)载入 [锁定料号的 part.yaml](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a35tcpg236-1/part.yaml)。按 [#135](https://github.com/f4pga/prjxray/issues/135) 记录原始和错配 ID；只把 `0x0362d093` 换成同网格 50T 的 `0x0362c093`，读取器必须在输出帧前拒绝。恢复后通过。
2. **所有帧、全部字。** 按 [CheckForPaddingFrames](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/xilinx/tests/xc7series/configuration_test.cc#L244-L319) 的分界规则，在本料号的六个区核对每区两个补帧和 101 字帧。上游[解码](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/include/prjxray/xilinx/configuration.h#L277-L354)会跨过补帧，并在最后一个有效地址停止取数。宿主另查 Type 2 长度、整段 2,189,680 字节与每个补帧，不把读回成功当成输入长度正确。逐一比较 [part.json 的有序枚举](../xc7_bank.py)与 `bitread` 实际吐出的 5,408 个地址和每一个字，不能省略零帧。用 [`-C`](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/tools/bitread.cc#L232-L258) 保留字 50 低 13 位并逐帧独立复算 ECC。另故意省略该选项；读取器会成功退出，但对照必须检出校验位被掩掉。
3. **业务含义与恢复。** 从 `xc7-transport` 的三种设计各取 `base`、`edit`、`restore`，加上 `mixed-line_store` 共十份实际文件读取，不使用构建报告中的选址或位值作为期望。参照物为同修订、同种子、已按公开表复查过的 `xc7-combined` 裸载荷。用有效的 CODE=9 传输冒充 CODE=8，帧地址和校验均合法；独立读回仍必须检出 `0x00400122` 和 `0x00400123` 字 51 位 15 的错值，撤回后逐字相同。此项不重复计算命令 CRC，也不把默认的解码成功当作逻辑实现通过。

## 构建边界

上游 [#1950](https://github.com/f4pga/prjxray/issues/1950) 和[修复 #2118](https://github.com/f4pga/prjxray/pull/2118) 涉及 C++14 与 C++17 混用；[#2559](https://github.com/f4pga/prjxray/pull/2559) 为内存映射头补 `<cstdint>`；[#2566](https://github.com/f4pga/prjxray/issues/2566) 是新版 Abseil 的弃用警告被当成错误。使用 Ubuntu 26.04 系统开发库与 C++17，向编译器显式提供标准整数头，保留警告，不改写上游解码逻辑。只编制本轮需要的库与 `bitread`，禁用上游自带下载及其他目标。X-Ray 源码（[ISC](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/LICENSE)）、数据库（[CC0](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/LICENSE)）、解码程序和帧转储仅在运行器临时目录内，不上传。

## 在 GitHub Actions 复跑

在 Ubuntu 26.04 x86-64 使用 `build-essential cmake ninja-build libabsl-dev libyaml-cpp-dev libgflags-dev`、Git、curl、Python 3.11+，从仓库根执行。输入须为同一次运行已通过独立检查的 `hardware/xc7-transport` 和 `hardware/xc7-combined`；第二个参数是尚不存在的临时目录。

```sh
bash experiments/stage194/targets/xray/check.sh \
    "$RUNNER_TEMP/hardware/xc7-transport" "$RUNNER_TEMP/xray"
```

查看 `xc7-transport/xray.json` 中每份读回的地址数量、含有效数据的地址、非零 ECC 数和故障诊断。只对比同稿的传输与独立裸载荷，不能用旧修订的文件替换本轮任一输入。外部命令、源码和工具构建均不参与生产。真实 `bitread` 直接读取 `<label>/work/out/image.bit`，不要求人为补充文件头，故障文件另存于临时目录。

## 焊球直达传输的独立反解 · 预登记

2027-01-02 UTC，起点 `cd44ae31`。继续使用上述锁定的上游 `bitread` 和同一台运行器中的 `part.yaml`。本组不修改原十份片内试验。检查同一器件包的外部连接，不把芯片上任一真实焊球混作已完成板卡验证。

- **防止误用片内窗口。** [上游 #2082](https://github.com/f4pga/prjxray/issues/2082) 提醒须核实瓦片类型；[直通配置规则](https://github.com/openXC7/nextpnr-xilinx/blob/bc9b234634cf80756b04ad4ea5f8e7a83293c425/xilinx/fasm.cc#L144-L167)表明通路的存在不能替代选择位。使用[同一批公开表和已登记反例](../xc7-io-plan.md)按实际封装、引脚和波形含义复查，不以 Xumi 的布线报告推导期望。
- **十份真实报文。** 原稿、两种输入脚序 × 两种输出脚 × 两种函数、撤回。每份由 `bitread -C` 直接读取：5,408 个帧地址、每帧 101 字、ECC 和原生发送的 12 个补帧均须与自然脚序 `xc7-io` 的同稿 FDRI 一致。按公开地址将外部工具实际吐出的字用于焊球解码；补帧由原传输核实，不由外部工具补造。
- **焊球、真值和反例。** 检查 K17、L17 两条独立输入到 A3/I2、A5/I4 的实际选源，解码 M19、M18 互斥的输出以及 HARD0 经 GFAN1 到 T1 的使能。每份在四种输入电平及 16 种空脚组合上核对 64 行。只换函数应恰好翻转 16 行，其他数据位不动。拿真实有效的 M18 传输误配 M19 预期，须在输出球处拒绝；把非对称函数交换输入后的有效传输误作原稿，须在物理第 4 行检出。两种故障的帧和命令校验均有效；异或的对称性不能证明接脚未交换。撤回应恢复原稿所有字节。

### 从同次运行的帧转储复查焊球

先让同修订的 `xc7_io` 和 `xc7_transport` 各自完成，再按上面的 `check.sh` 构建并运行外部读取器。保留其临时目录，从仓库根执行：

```sh
python3 -B -m experiments.stage194.targets.xray.pads \
    "$RUNNER_TEMP/hardware/xc7-transport" "$RUNNER_TEMP/xray"
```

`xc7-transport/xray-pads.json` 记录每稿的 5,408 个帧地址核对数、非零地址、输入焊球、实际选择、输出、逻辑表及反例首差。每个 `io-<稿名>/work/out/image.bit` 的命令由[独立传输检查](../xc7_transport.py)核对，帧字来自上游工具，用[公开表恢复接脚](../xc7_io.py)，而非读取布局或声明中的连线。外部工具跳过的补帧只从同一份实际传输取回并要求全部为零。不要把构建目录与帧转储加入公开附件。
