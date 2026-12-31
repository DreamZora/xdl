# 第 31 阶段 · 双时钟传感器采集

## 事前约定

以 `0c6e7f3` 的默认发布构建 `5315edc05682046c7e0fa53432965024610356db9756113dd5bdf9e88c9e3bdb` 验证新工程。未用本题调整语言、库或硬件优化。验收对象是普通 Xumi 实现的在线采集与查询电路，固定八个传感器，每个传感器分别上报两个八位字段。实际用途包括分时采集温度与湿度、主机独立轮询各槽。数值为原始码，工程不做单位转换。

- 实际项目位于 `project/xumi.toml`。顶层 SampleHub 依赖采集和存储两个版本化包。二者各自声明同一个逻辑库，打包、拆包与掩码为普通 Xumi。要在锁定工程上构建，逐个核对实际绑定与输出。
- 两时钟均上升沿触发，共同低有效复位异步断言。各域按两个本地沿释放，异步 FIFO 还要等两级看到对端释放。采集端在 `sample_valid & sample_ready` 时提交 `slot[3], lanes[2], reading[16]`，阻塞时发送方保持整个样本。深度四的 FIFO 按顺序送至主机域。`enable` 仅控制主机端出队。沿后 `applied, updated_slot, updated_lanes, updated_value` 表示刚取出的原始样本，未取时为零。
- 槽号 0～7，lanes 的位 0、1 分别更新低、高字节。掩码 0 仍消费一项，不改变内容或有效位。物理 RAM 无初始化，复位保留物理内容，但清除全部字段有效位并丢弃在途样本和未取的查询响应。软件应读到无效位及对应零值，不能假设 RAM 上电为零。
- 主机第三个本地释放沿后查询口开放。`query & query_ready` 接受 `query_slot`，沿后 `reply_valid, reply_slot, reply_lanes, reply_value` 给出当沿写前的快照。与更新同址也取旧值，下一次读才见掩码合并的新值。响应有效时遇 `take` 才交付，可同沿替换。未取时全部字段保持，采集可继续。无响应时有效位为零，其他字段保持最近快照，复位全零。
- 先生成独立软件预期，使用无界序号、按时钟本地计数的两次观察、样本队列及可空字段表，不照抄灰码或掩码逻辑。事件下标从零开始。检查停任一钟、对端尚未启动、满后停钟、阻塞中写相同槽、同时沿、复位打断释放、复位撞写、反压、同址交接、四种掩码、所有八槽与排空。随机输入固定种子。每次复位前后的保留或取消分别计数。
- 正例须经解释器与 SV、Verilog-2001、字级及位级 RTLIL 各自综合前后逐事件一致。转换预综合 RTLIL 和综合使用独立进程，先单独解析输出再加载测试台。按复位与输入先稳定、同一时刻再送时钟，不能把竞态当作器件时序结论。
- 预置故障为打包字节互换、响应槽号翻转、局部写掩码错误、忽略出队使能、同址时误取写入值。各自从同一工程副本运行，保存首差，另验缺失依赖与锁失效。第一组 directed 供独立的双故障实验。预期数据入口为 `experiments.stage31.reference.cases()`，每组是按事件排序的 `inputs` 与 `expect` 对象列表。

## 从仓库根运行

Python 3.11+，实际使用 3.14.4。完整复测还需要 PATH 中的 Yosys 0.52、Icarus Verilog 12.0 和 vvp 12.0。源码和测试均在本地，无外部器件或固件依赖。

```sh
set -eu
cargo build --locked --release --bin xumi
exe="$PWD/target/release/xumi"
work=$(mktemp -d "$PWD/target/check31.XXXXXXXX")
python3 -m unittest discover -s experiments/stage31 -t .
python3 -m xumi_tools.project experiments/stage31/project/xumi.toml --compiler "$exe" --locked --inputs
python3 -m experiments.stage31 --compiler "$exe" --compare experiments/stage31/results.json \
  --save "$work/report.json" --export "$work/inputs"
```

最后一条加 `--quick` 可省略外部仿真与综合。此时仍核对工程、解释器、四种导出、故障和拒绝。完整命令默认同时运行四个硬件任务，可用 `--jobs 1` 降低并发。`--compare` 比较观测数据和导出摘要，允许编译器及工具指纹改变，使用前另查输出中的 `tools`。请把 `--export` 指到新目录，脚本会留下六份带完整预期的 JSONL。

### 只用 Xumi 回放一次采集

在上述环境中执行。命令读取已导出的 83 个事件，逐项检查掩码、写入与查询响应。最后一条记录的 `events`、`checked` 都应为 83。

```sh
(
  cd experiments/stage31/project
  "$exe" SampleHub.xum --lib capture/Capture.xum --lib storage/Latest.xum \
    --library sample.codec=codec/entry.xum --events "$work/inputs/directed.jsonl" --known-bits
)
```

原 [xumi.toml](project/xumi.toml) 不依赖预先生成的轨迹。完整脚本复制项目，再在临时根清单中登记 `[tests]` 和同一份六组激励。先用原锁冷构建、执行测试，再从同一缓存取结果对照。另一次独立 CLI 运行将六组顺次串联，各组开始都断言复位。

- [参考模型与时钟](reference.py)负责预测全部端口。[覆盖检查](coverage.py)检查源端保持、传输守恒、字段组合和排空。
- [硬件回放](hardware.py)检查实例图、时钟、存储形状、输出与来源图摘要、四种硬件格式及综合后输出。
- [故障](scenarios.py)只注入临时副本。先检查依赖锁拒绝，再直接向编译器传入变更后的文件检查行为。保留原工程和原锁。
- [完整档案](results.json)记录六组事件及预期的 SHA-256、导出摘要、逐组计数、失败位置、物理字检查和 56 次硬件回放。见[阶段报告](../../docs/stage-31.md)。
