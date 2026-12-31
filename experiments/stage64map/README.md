# 第 64 阶段　双域缓冲工程的映射后回放

## 事前判据

- 复用第 61 阶段的三份固定 SG13G2 Liberty，用 Yosys 转出数字单元模型。对 `dual` 同一份实际 `cells.json` 按三角分别运行[通用回放器](../../xumi_tools/replay/runner.py)。模型、网表、契约、向量均随回放结果记录摘要。只用可信输入。
- 对照独立的 [队列与握手事件](../stage64flow/README.md)。从第一行起逐位检查全部输出，覆盖冷启动未知位、反压、停钟、同时沿、缓冲和传输中的同步清空。不跳过预热期。重复执行和三个模型不增加独立事件数。
- 逐个核对状态的时钟连接、计数器到输出的位序和每个触发器异步控制脚。队列应保留两位占用状态。核对实际使用单元与模型，区分展开触发器、存储宏和层次元数据。缺模型或缺引脚不能算通过。
- 在同一映射上替换队列连接、同步清零路径等。保持单元总数，记录首差端口与不匹配事件数，区分已检查连线和仅由激励发现的行为错误。独立检测旧摘要和重新绑定后的缺失模型。
- 验收只讨论理想时间下的数字行为。模型不模拟亚稳态，组合逻辑无路径延迟。静态时序和完整交付重建单列。

## 从仓库根复测

按[双主钟任务](../../docs/stage-61.md)准备 SG13G2 Liberty、OpenSTA、Yosys 和 ABC，另需 Icarus 12。只使用可信输入。各命令要求新的输出目录。

```sh
cargo build --release --locked --bin xumi
python3 -m unittest discover -s experiments/stage64map -t .
work=$(mktemp -d)
python3 -m experiments.stage64flow --compiler target/release/xumi --out "$work/flow" --compare
python3 -m experiments.stage64sta --compiler target/release/xumi --liberty "$XUMI_LIBERTY" \
  --out "$work/sta" --compare
python3 -m experiments.stage64map --design "$work/sta/related" --flow "$work/flow" \
  --liberty "$XUMI_LIBERTY" --out "$work/map" --compare
```

`--compare` 要求使用归档输入摘要，并逐项复核[正常回放与故障](results.json)和[单边复位反例](reset.json)。去掉该选项可生成新结果，生成时的摘要只用于校验本次传递的文件是否一致。各工艺角的交付目录中保留模型、完整契约、摘要与回放结果。例如，独立复查典型角可运行以下命令。

```sh
model="$work/map/typ_1p20V_25C"
python3 -m xumi_tools replay "$model/contract.json" --netlist "$work/sta/related/cells.json" \
  --vectors "$work/flow/vectors.jsonl" --model-root "$model" --receipt "$model/receipt.json"
```

[结果和边界](../../docs/stage-64map.md)单列数字行为、物理连接与时序。单侧复位验证复用六组输入。两个预期失败还要再用包含虚假交付的全部输出序列重放，验证首差及后续各个事件。
