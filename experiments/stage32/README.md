# 32　显式事件、多故障与草稿复测登记

基线 `0c6e7f3`，默认 Rust 解释器 SHA-256 前缀 `5315edc0`。只修改可选工具和本组实验。保留第 27 阶段的接口及归档。旧工具只检查隐式单沿，遇到多域拒绝推断。按样本、相位和引脚计数还无法分开同一观测位域内已经修好与仍错误的部分。

| 输入 | 首次运行前的判据 |
| --- | --- |
| [PipeAdd 多包工作区](../logical_project/workspace/xumi.toml) | 两个包分别翻转低位与进位。穷举两个四位加数，按流水延迟检查五位和。两处故障同时出现，按引脚合计仍错，两次单修各消掉一个错误位。检查上电未知、包内同名引用、相同签名的过期实现 |
| [Relay](../../examples/stage8c/Relay.xum) | 用 [8c 的独立队列](../stage8c/oracle.py) 的定向和短测日历，保留同时沿、停钟和重新复位。生产者计数改错，另把接收端累加值改成上一项。只保留接收端故障时仍应在事件 65 的 total 看到 1→0。必须按真实事件查寄存器更新，两个钟不能共用一个沿编号 |
| 第 31 阶段 SampleHub | 在上述工具与测试完成后再接入新工程。复制工程，以该阶段独立的 directed 事件为判据。事先约定 Pack 交换输入两字节，Latest 将查询标签异或 1。保留装包、异步传递、回复和复位边界。不根据首差调整查询策略。若某个故障未触发则记为遗漏 |

每组分别记录原版、同时两个故障、两次各修一份、合修、撤销、磁盘恢复与旧来源拒绝。用同一预期检查首差的事件、引脚、数据、同刻其他引脚与整段结果。变换判据或只缩短观察窗口不能算修补。区分按位已消除、仍有差异与新增差异。验证失败包在空目录复现，来源变化后另用文件核对。记录未展开的候选和不能证明的内存、跨域来源。静态候选与实际修改分开，不能推断因果或真人、AI 修复效率。

从仓库根使用 Python 3.11+ 与默认 release。

```sh
cargo build --release --locked
python3 -m unittest discover -s experiments/stage32 -t .
python3 -m experiments.stage32 --compiler target/release/xumi --verify
python3 -m unittest discover -s experiments/stage27 -t .
python3 -m experiments.stage27 --compiler target/release/xumi --verify
```
