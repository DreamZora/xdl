# 两个 ID 同时在途的 AXI4 突发目标

## 预登记

沿用 [R6c 五通道子集](../../r6c/contract.md)，保留 [DmaPair](../../../examples/dma/DmaPair.xum) 的 32 位、单比特 ID、整字 INCR 与 1～4 拍范围。这次交付的是**目标端**，不是修改主端的复制程序。两笔同 ID 也允许一起挂起，读写各自两槽，写数据按 AW 顺序归属。后发地址只能在 ID 不同、对应响应未锁住时优先返回。W 可先于 AW 举起；目标仅在接受对应 AW 后接受 W。

- 显式 `--library-root` 引入目标及被动监测器。独立主端和整数模型从输入计划生成逐沿预期；分别检查地址、每笔生效写、读值、B/R 交付、背压、停顿、同时读写以及复位。复位清队列，保留已写字节。同址同沿取旧字。
- 覆盖两个 ID 同时在途、同 ID 第二笔先受阻、异 ID 第二笔先返回、同拍读写、写数据领先及地址领先、首尾掩码、停顿下保持、读写复位取消。映射窗口跨越 4 KiB 页界，覆盖恰好到页尾的正确访问与跨页拒绝。坏突发和错误响应不冒充合规事务。
- 负例实际修改故障源码：放宽同 ID 约束、去掉页界、交换返回 ID、重复写或忽略字节掩码。独立预期定位首差；恢复重跑。每个正常样本对照两种引擎及 Verilog、SystemVerilog、两级 RTLIL 的综合前后结果。典型工作负载另用 R6c 独立通道模型核对握手规则。

## 重放一次跨 ID 超越

从仓库根运行。只需默认程序、库根、RAM 镜像和刺激：

```sh
x=target/release/xumi
d=experiments/stage151/burst
"$x" "$d/store.xum" --library-root "$d/lib" --image WORDS="$d/words.hex" --sim "$d/short.jsonl"
```

[13 拍](short.jsonl)先给 ID 0 的两字突发，再给 ID 1 的单字请求；沿后第 7 拍同时看见 BID 和 RID 为 1，读到 0x4a9876bb。第 8 拍改变偏好、两个应答都不接受，原应答仍保持。第 13 拍完成排空。读写两端与采样顺序见[报告](../../../docs/stage-151-burst.md)。

## 独立验收

```sh
jit=target/static-orc/x86_64-unknown-linux-gnu/release/xumi
python3 -m experiments.stage151.burst "$x" --jit "$jit"
```

宿主 Linux 需 Python 3.10+、bubblewrap、ldd、readelf、Icarus 12、vvp 和 Yosys 0.52。对可信静态程序及带运行库的程序分别隔离：无 Python、网络或仓库挂载。仅复验仿真时加 `--simulation-only`；省略 `--jit` 只查解释器。主机的 Python 代码生成独立预期、构造注错并驱动外部综合，不参与用户硬件的编译或执行。

- [整数模型](oracle.py)用待办队列和 32 个字节计算预期，地址传输与数据传输分别记账。先检查读出再落写，复位保留 RAM 内容。不读取 DUT 输出生成输入。随机段固定种子 151；另按 [R6c 五通道判据](../../r6c/protocol/__init__.py)检查实际轨迹的 502 拍合法输入。40 拍越出子集的负例分开统计。
- [验收入口](__main__.py)传入缺库、恢复、被动监测故障、六次源码注错及恢复。常驻请求分别用两个引擎核对完整轨迹、首错位置、已交付前缀和最终计划复用。额外不带预期重放重复写，检查实际累积次数。
- 原始 RTL 独立按 2005、2012 模式解析。复用[逐沿硬件检查](../../stage143memory/hardware.py)，四种产物各自综合前后核对所有输出，首个复位前不要求确定输出。
