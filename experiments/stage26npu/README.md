# 第 26 阶段　N5 部分和存储复核

沿用 [N5 的授权、固定输入与本地构建目录](../n5/README.md)。只对原 nv_small 直接卷积配置下结论。上游源码、生成树、临时变体、向量与工具日志留在未跟踪的 `target/`。不改写原记录。

## 预登记判据

1. 复查原始观测版，锁定 367,500 个有效点积、首个可区分反馈差异 tick 56904（第 0 路部分和应为 −16851，实际 13979），对照完整写回 24,576 字节与 CRC32。默认模型原始错误应为 939 个字节、`532dc722`，替换后的正常结果应为 `3d870ff3`。判断来自独立软件模型，不能按驱动的错误标签方向判读。
2. 临时增加 16×272 存储接口观察，沿地址与时钟追到实际写入、读回和上游下一拍采样。剔除新增记录后，原有日志摘要应与历史路径相符。另用普通整数逐地址记录 16 项和有效性，区分未写、同址、错延迟及错地址。不预设责任在 RAM、前端、仿真调度或调用方。
3. 用相同激励在独立边界复核。从短序列缩减，分别检查无冲突与读写同址的可观察差异。一次只改变一项条件，保留原失败。若首差消失，检查哪一层接线、时钟或模型约定改变，不能只凭最终 CRC 给出唯一根因。
4. 把 [N5Dot](../../examples/n5/N5Dot.xum)、[N5Product](../../examples/n5/N5Product.xum) 与 [Mul8](../../examples/mac/Mul8.xum) 作为真实跨库层次选择。按第 20 阶段的逻辑库入口迁移，检查层次和实际向量，保留漏掉第六号乘积的故障。重接上游时区分完整回放与单独片段验证。任何新写法必须不依赖这个工程的名称或用途。

## 原系统复测

跨库迁移和重定位使用 [`612db20c` 的冻结输入](../example_history.py)，其中 `N5Dot` 有八个独立命名的乘积实例。当前[原生工程](../../examples/n5/README.md)用静态循环展开同一组通道。

使用与 N5 相同的 Linux 工具和已准备的 `target/n5` 环境，含生成树、观测版二进制、离线输入和本地 Verilator 5.048。观测版在本机留存于 `outdir/nv_small/observed/VNV_nvdla`，如按原脚本重新构建为 `obs`，用 `--program` 指定。每次用空的新目录。完整运行的二进制、合流日志、分离探针及摘要留在各目录。

```sh
work=target/stage26npu/round1
for mode in original default explicit sample
do
  python3 -m experiments.stage26npu.system "$mode" --out "$work/$mode" --jobs 4 || exit 1
done
python3 -m experiments.stage26npu.analyze "$work"
```

`original` 复跑旧可执行，`default` 用相同模型重建并记录两个边沿。仅在 `explicit` 中将 RAM 作为显式输入提前送入 Verilator，再以相同顺序在 `sample` 中将读输出锁存改为读时钟上升沿采样。还可另跑 `fpga`。离线脚本识别预期的失败只接受退出 1 且核心日志摘要与历史失败完全一致，其他异常都中止。分析脚本对每份不同的核心日志重算独立参考与总线结果，按实际写入建立 16 行整数记分板，逐个读请求比较下降沿输出及下一上升沿捕获，另核对写和读输入锁存、前三行内部阵列、延后使能及下游实取整行。没记录的阵列位置按接口行为检查。

## 跨库工程

使用同一个 `work`。需要 N5 已提取的 `target/n5/units/dot/vectors.jsonl`，摘要按 [units.json](../n5/units.json) 校验。缺少该向量时，可先在干净 N5 实验环境中从 `fpga.log` 以 `python3 -m experiments.n5.vectors` 重新提取。

```sh
python3 -m experiments.stage26npu.migration --out "$work/migration" --jobs 4 \
  --compiler target/p20/default/release/xumi --baseline target/release/xumi
python3 -m experiments.stage26npu.analyze "$work" --migration
```

在本地临时目录生成两个逻辑库入口和三个 Xumi 源文件。上层显式别名 `P.N5Product`，下一层使用默认名 `mul.Mul8`。以 `--units-only` 只做向量、故障、SV 命名与实例数量检查。完整运行用当前编译器重新生成全部十个 Xumi 单元，接入 N5 原有替换边界，并复查同两边沿的 RAM、整个计算流水和实际总线写回。

## 独立 RAM 边界

Icarus 12.0 需要在 `PATH`。使用同一份 `default/trace.log` 的每个核心时钟请求，保留空闲拍，不把停钟期间的绝对时间当成额外请求。按 10 ns 周期重新驱动。短序列先写入两行不同值，交替读，随后同址同时读写，最后回读。短序列故意碰撞，完整序列没有同址冲突。两个模拟器都在上升沿以非阻塞赋值送出下一请求。检查同一边沿下游寄存器已经采到的旧请求响应，等到下降沿再打印。

```sh
for variant in bank fpga xumi no-pulse collapsed
do
  python3 -m experiments.stage26npu.replay "$work" icarus "$variant" || exit 1
done
python3 -m experiments.stage26npu.replay "$work" notiming bank
for variant in bank no-1ps no-10ps no-pulse collapsed
do
  python3 -m experiments.stage26npu.replay "$work" timed "$variant" || exit 1
done
```

`bank` 直接实例化上游原始 RAM bank，固定功能模式，以读写使能门控时钟。省去 DFT 包装和外层控制器。其余模型只在工作目录产生。`no-1ps`、`no-10ps`、`no-pulse` 分别去掉输出开启的第二段、第一段和两段延迟，`collapsed` 去掉模型中全部 11 个连续赋值延迟。`fpga` 和 `xumi` 各自使用原上游 FPGA 仿真模型和本次导出的 N5Partial。构建和运行日志、激励、整行读回及摘要分开保存。回放保留原始失败，最后统一核对预期差异。

```sh
python3 -m experiments.stage26npu.verify "$work"
```

只核对仓库中保存的摘要和检查器反例可运行以下命令，不需要上游工程，也不会重建或运行硬件。

```sh
python3 -m experiments.stage26npu.verify
python3 -m unittest experiments.stage26npu.test_review
```

## 搬移库与映射失效

```sh
python3 -m experiments.stage26npu.relocate --out "$work/relocate" --compiler target/p20/default/release/xumi
```

仅改 `--library math.mul=...` 所指目录，实际移动原库。两次都校验五处文件摘要和十七个实例路径，比较关闭源注释的两种 RTL 和两种 RTLIL，并用新工程拒绝旧映射。可单独运行，无需上游源码。
