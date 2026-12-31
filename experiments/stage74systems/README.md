# 第 74 阶段的系统负载判据

一次生成两份编译器共用的输入。只使用随仓库固定的源码、固件镜像、独立模型及历史引脚记录。生成时不运行待测程序，不把它的输出填入预期。生成、写盘、判据自检都在测量区间之外。

| 键 | 实际电路 | 预期来源 | 完整长度 |
| --- | --- | --- | --- |
| `r6c` | 流水核与 DMA 争用共享 RAM，`pipe/race` | [独立逐拍模型](../r6c/system.py)及结束后 256 字扫描 | 3,031 拍 |
| `n4b` | 中断模式计算阵列、CPU 与共享 RAM，`irq` | [独立逐拍模型](../n4b/board.py)及结束后 1,024 字扫描 | 8,153 拍 |
| `r8` | 双时钟、缓存交接、无调试端口，`handoff` | [四种硬件输出回放的外部引脚记录](../r8/hardware/results.json)给出时间，按串口帧格式重建每一步，核对原记录摘要 | 24,001 个显式事件 |
| `ram` | [60ram](../stage60ram/) 的 256×16 同址掩码转发 | 独立逐位更新，逐位写后撤去转发再读 | 9,546 拍 |

主测从初态开始取前 2,048 行，另用 `--full` 完整重放。每行传全部输入和全部沿后或事件后输出。前缀应触发总线竞争、阵列装载、看门狗与 GPIO 改变、掩码写与无转发读回。不得把前缀计作固件通过、完整串口输出或全地址扫描。R8 的 GPIO 回送按上一事件的已知外部值产生，不随待测输出改变。历史时间戳只约束该配置的数字行为。

独立复测再比隐式沿前值，包括首拍无观测，检查行号、行数、终态汇总和首差。R8 仅比事件后值。输入发生变化、遗漏输出或使用错误镜像都不得沿用原结论。这里不测器件时序、布线、板卡或 ORC。

## 复测

四组历史判据固定在 Git 修订 `e0ba2fd0`。RAM 的源码和镜像按当时的 `ice40.ram 1.1.0` 报告核对。若本地缺少该修订，须先补齐 Git 历史。

从仓库根运行，需 Python 3.11+。后两条命令用指定的编译器分别重放前缀和完整轨迹，输出程序、输入、实际观测的摘要及各组故意翻转一位的首差。

```sh
python3 -m unittest discover -s experiments/stage74systems -t .
python3 -m experiments.stage74systems --compiler target/release/xumi
python3 -m experiments.stage74systems --compiler target/release/xumi --full
```

计时脚本调用 `from experiments.stage74systems import build` 和 `build(work, compiler, full=False)`，两参数为 Path。返回值按上表键名索引，`top`、`libs` 和 `images` 使用绝对路径，`params` 为空字典，`events` 选择输入模式，`rows` 含 `inputs` 与 `expect`。开启 `before=True` 会像独立复测一样为第二拍起的隐式沿加入 `before`。对于一次配对，只生成一次，共用同一目录及输入，最后由调用方清理工作目录。请勿将两种检查强度混合统计。
