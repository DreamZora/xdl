# 第 115 阶段独立验收

[场景和预算](../engineering/README.md)在 `9985029e` 登记，[题面、判据](spec.md)和原始向量生成程序于 2026-12-29 15:37:19 UTC 隔离完成。公开候选 `6a65ef8e` 于 15:43:26 UTC 冻结后才试迁移。两份模板和作答在 `414a7524` 揭示，不能再作新的独立任务。

[分拨模型](oracle.py)为每路维护一个独立的待发值和一个深度 1 的队列。消费、换入和同步复位分别记账。检查 [两个具名叶](parcel/plain/)和[一个泛型叶](parcel/typed/)的西、东、事件三个实例，按原始引脚位型检验两个记录口以及保留编码在内的枚举。错误修改后，在常驻会话中撤回，核对与干净构建相同的诊断、签名、IR、网表映射、四种输出与轨迹。

[配对任务](edit/TASK.md)先发泛型、再发显式，两个新会话各只读取共同题面和本臂的 `display*.xum` 起始文件。允许看顶层 `--emit ir` 的编译失败诊断，最多再修复两次，编译通过即收卷。时限 15 分钟；起止为各稿读题前、写完最后一个文件后的系统纳秒时戳，不含等待反馈。两臂不读取顶层或隐藏刺激。默认模型具体修订与 token 无法观察。

从仓库根用同一候选复跑。需要 Python 3.11+、Yosys、Icarus、vvp、GNU diffutils。以下命令对照留存作答，不重新发题：

```sh
cargo build --release --locked --bin xumi
python3 -B -m experiments.stage115hold target/release/xumi >target/hold115.json
diff -u experiments/stage115hold/results.json target/hold115.json
```

[逐项结果](results.json)的 `parcel.counts` 按西、东、事件排列，每项为接受、交付、复位取消数。硬件成本使用 Yosys `synth -flatten -noabc`，不折算为器件资源。每条轨迹核对首次复位后的沿后值，其余拍同时观察沿前和沿后。本轮只测已知输入。补查 `undo` 在揭题后加入，不计入首次隐藏检查；见[具体反例](../../docs/stage-115-hold.md#首次验收漏掉的撤销)。
