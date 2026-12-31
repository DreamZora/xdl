# 60　停顿流水线的综合后回放与物理引脚

[两路同步流水线](../examples/stage58/Tagged.xum)的正常实现通过了全部 4,100 个事件和七条端点检查。**只回放数字行为会放过一份引脚接错的实现。** 该变体同时互换数据和标签的输入与输出，又相应调换两路复位编码。保留外部单元时，同一条轨迹的数字比较仍全部相符，七个物理引脚中四个接错。

## 判据

[预登记](../experiments/stage60pipe/README.md) `43f0386b` 沿用[第 58 阶段](stage-58eda.md)的工程、独立移位队列和五种故障。每份独立副本均核对源码、包和事件摘要。Xumi 原生制锁、验锁并选中器件后，六份工程的逻辑解释结果都符合预期。改动物理实现必须再检查真实网表。

[构建程序](../experiments/stage60pipe/__init__.py) `19aa084f` 从原生输出的绑定 Verilog 生成两份真实的 Yosys `synth -flatten` 网表。仅删除记录作用域的 `$scopeinfo`，保留其余单元。前者把模型综合成实际触发器和逻辑门。后者以 `read_verilog -lib` 保留指定的 `LabTagged` 单元，在回放时显式传入锁定的外部模型。两种视图分别声明各个变体的准确单元数，便于观察真正的故障首差。外部视图还要求七个引脚连接正确。完整展平后这些引脚消失，连接检查标为 `not_run`。

[验收程序](../experiments/stage60pipe/__main__.py) `e98036a3`、`d6a8d323` 记录同一受控构建的合同、网表和轨迹摘要，再调用通用回放命令。可检测交付物交换，凭据需由可信构建者保存。每份网表共 4,100 个事件、1,025 个上升沿。第一个事件时钟为低，两路输出都应未知。上升沿仅改变时钟，停钟时切换数据和控制，下降沿观察保持。包括 16 种旧状态与 16 种输入组合，另有装入、排空和复位的采样。每次观察都检查两个输出。

## 结果

[两次实测一致](../experiments/stage60pipe/results.json)。两种视图的差异事件数和首差均与独立队列及 58 的原始回放一致。下表中两种视图共用每行的事件数和首差。事件从 1 开始。

| 物理变体 | 差异事件 | 首差事件 | 首差端口及预期 → 实际 | 外部引脚错误 |
| --- | ---: | ---: | --- | ---: |
| 正常 | 0 | 无 | 无 | 0 |
| 提前一级输出 | 2,819 | 6 | `tag_q` 1 → 0 | 0 |
| 互换输入 | 1,024 | 98 | `q` 1 → 0 | 2 |
| 暂停时漏复位 | 384 | 142 | `tag_q` 1 → 0 | 0 |
| 不响应暂停 | 384 | 34 | `q` 0 → 1 | 0 |
| 互换输入、输出与复位编码 | 0 | 无 | 无 | 4 |

另有十项输入与模型反例。删末事件、漏掉第 142 个事件的标签期望、换掉锁定模型、删一个触发器、在原凭据下换成数字上等价的另一份网表、初始时钟为高、上升沿同时改数据、全程无上升沿均须报错。

另两项保持网表、七条连线要求及输入轨迹不变，分别为修改后的 `LabTagged` 模型重新登记摘要，确保能进入模型展开检查。两项均拒绝回放。

- 新增一个恒为零且未连接的输出脚。即使其他引脚和输出都正确，工具也必须从网表内声明的接口与模型的实际端口差异中发现额外引脚。
- 维持端口一致，让输出数据位与未驱动的内部线 `floating` 做异或。Yosys 在展开后精确报告 `LabTagged.\floating` 被读取却没有驱动。

数字比较覆盖本次轨迹，未分析器件时序、跨域协议或上板行为。

## 从仓库根复测

使用默认 release、Yosys 0.52 和 Icarus 12.0。只对可信输入执行。下列命令先核验离线归档，再创建新目录重新综合、回放并核对全部故障。比较时仅允许编译器摘要变化。

```sh
cargo build --locked --release --bin xumi
python3 -m unittest discover -s experiments/stage60pipe -t .
work=$(mktemp -d)
python3 -m experiments.stage60pipe --compiler target/release/xumi --out "$work/pipe" --compare
case_dir="$work/pipe/original"
python3 -m xumi_tools replay "$case_dir/leaf.plan.json" \
  --netlist "$case_dir/leaf.json" --vectors "$work/pipe/vectors.jsonl" \
  --model-root "$case_dir/local" --receipt "$case_dir/leaf.receipt.json"
```

把 `original` 换成 `rerouted` 可查看等价错接，第二个回放命令预期退出码 1。查看完全展平的版本则把 `leaf` 改为 `flat` 并去掉 `--model-root`。
