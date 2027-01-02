# 同一组器件数据能否直接交给冻结程序

**可以。** 冻结程序 `d1bfd340` 直接接收后来提交的 XC7 寄存反馈和 Cyclone V GPIO 描述，并重放 XC7 Bank 14 组写。它与开发程序 `64575bfa9` 各自产生 47 份交付，配对的电路、布局和镜像逐字节一致。

## 实测：两版程序独立通过三组检查

2027-01-02 UTC · [Actions 53319933140](https://github.com/DreamZora/xumi/actions/runs/53319933140) · Linux x86-64，Rust 1.99.0 · [逐项差异和故障记录](../experiments/stage194/targets/frozen/evidence/53319933140/report.json) · [两版原件](../experiments/stage194/targets/frozen/evidence/53319933140/original.tar.xz)

| 工程 | 每版交付 | 独立反例 | 原生拒绝 | 每版从镜像还原的行为 |
| --- | ---: | ---: | ---: | --- |
| [XC7 Bank 14](stage-194-xc7-stepdown.md) | 16 | 14 | 1 | 两份片内稿的 54 个组位全为 0，其余 14 份接入焊球后这 54 位全为 1 |
| [XC7 时钟与寄存反馈](stage-194-xc7-feedback.md) | 19 | 14 | 3 | 区域和全局两条时钟路径、上下沿、SR 及查表控制共回放 399 次事件 |
| [Cyclone V GPIO](stage-194-cv-gpio.md) | 12 | 8 | 3 | 每份与 Mistral 核对 22,666 位；11 份各 256 种电平，片内对照 64 种 |

两版均检出全部 36 个独立反例，7 个无效工程均拒绝交付。错稿的首次偏差位置、实测值、预期值以及原生诊断文本均相同。例如，把 AFF 的上升沿改成下降沿并修复两层校验，首差均出现在事件 2：Q 仍为未知，而非预期的 0。三组撤回均恢复。

## 程序和题目分别固定

两版程序均显示 `xumi 0.1.0-alpha.1`，以各自源码修订区分。`b8f04b7f` 在这里是工程与验收器版本；[此前在该版上的观测](stage-194-xc7-feedback.md#实测换时钟通路不改变采样结果)不计入这 47 对新交付。

| 身份 | 固定来源 |
| --- | --- |
| 冻结程序 | `d1bfd340b15ad125eb5839a5dc7c19a94eb9c9af30af8b0e79e520d569beb5aa`，按 [Git 快照读取器](../experiments/evidence.py)在独立源码和构建根执行 `cargo build --locked --release --bin xumi` |
| 开发程序 | 本轮为 `64575bfa923686d36ff9208bf513f73a3c89a1a4a75d59d095be433636910896`。取同次 Actions 的 `target/release/xumi`，配套 `revision.txt` 必须等于当前 Git HEAD |
| 两边共用的工程、制包输入和验收程序 | `b8f04b7f200c143107c438f57d84cf327f44d7a753a3f26c6f08b3200cfb8757`。I/O 内部脚序对照仍从原修订 `944fff3064e48f841b178404edd91c60bc7a6bd6c05288b31be9c81f1c911d63` 取输入 |
| 独立读取 | 同场构建的 [X-Ray](../experiments/stage194/targets/xray/check.sh) `c9f02d85`、数据库 `0a0added`，以及 [Mistral](../experiments/stage194/targets/cv-options/check.sh) `665cb3c2` |

## 执行与原件

手动启动 CI，选择 `validation=pir` 并开启 `frozen_devices`。默认不重复编译冻结版。需要完整 Git 历史、上表的开发程序、bubblewrap 和已编好的两个独立读取工具。以下三个目录依次为**新的**输出目录和两个上游工具目录。

```sh
python3 -B -m experiments.stage194.targets.frozen \
    "$RUNNER_TEMP/hardware/frozen" "$RUNNER_TEMP/xray" "$RUNNER_TEMP/mistral"
```

[入口](../experiments/stage194/targets/frozen/__main__.py)只新增一次冻结程序构建。两个器件族可并行，两版程序分别从空目录开始。用独立 Python 进程载入固定修订的[验收函数及依赖](../experiments/stage194/targets/frozen/run.py)，不读历史执行报告。每次向隔离环境仅传该程序、本次工程和声明的器件数据。X-Ray 和 Mistral 在外侧读取，不能为原生生产提供任何位流片段。

- XC7 重新生成逻辑、跨区和存储的原始帧及命令流，分别用上游 `bitread` 核对命令流、焊球交付与 I/O 对照。基于同版程序产生的原电压对照检查 16 份组写，再检查 19 份时钟反馈。
- Cyclone V 从公开选择器和 H3 链路重建所需对照，经核心列、传输、外围与选项的原验收，再从 12 份新报文读回 GPIO 和角区选择器。没有复用另一版的编制包、默认值报文或读回结果。

查 `report.json` 的 `frozen`、`development`、`checker_revision` 和 `projects`。各实验报告顶层 `revision` 标识受测程序，`input_revision` 和 `checker_revision` 分别标识工程与验收器；编制收据内的 `revision` 是器件描述版本。`original.tar.xz` 按程序分开保存三项的实际交付物、命令、仿真结果与前置验收报告，不打入工具检出、编译缓存或重复的前置大文件。

## 哪些差异阻断通过

两边各自通过原验收才可[逐项目对比](../experiments/stage194/targets/frozen/compare.py)。每边应有 47 份交付、36 个独立读端或输入反例、7 个原生拒绝。逐项检查拒绝码、退出状态及无产物，再比较行为记录和独立反例的具体首差。电路、布局与镜像按原始字节分别比较；路径及首个偏移见 `first_differences`。不同错误详情与前述结果分列，新增定位文字不算硬件差异。缺样本、行为或硬件不同、原判据失败均不通过。

本次使用已公开题目，只覆盖指定窗口。XC7 无 START，Cyclone V 未确认完整外围和 CLKOUT 极性；两器件的电气、上板与时序签核不在此测试中。
