# 单槽广播与独立背压

试用库根为 `experiments/stage108/lib`。从仓库根运行：

```sh
d=experiments/stage108
target/release/xumi "$d/split.xum" --library-root "$d/lib" -P W=8 --emit sv
```

[试用组件](lib/trial/broadcast.xum)沿用[第 97 阶段逻辑](../stage97/additions/scatter/lib/trial/broadcast.xum)。`import trial.flow` 后例化 `flow.broadcast[N = 2, W = 8]`。正整数 N 为接收端数，W 为每词位数。第 i 路用 `ready_out` 和 `valid_out` 的第 i 位、`data_out` 中从 W×i 开始的 W 位。无效路数据为零。[两路示例](split.xum)把低位接 A、高位接 B。

- 上升沿、同步高复位。复位沿取消所有未交付副本，不接受也不交付；复位不会组合屏蔽沿前的旧引脚。
- 非复位沿按沿前值握手。上游须保持有效和数据直到 `ready_in` 或复位。每个接受的词只存一份，各路分别在第一次有效且就绪的沿交付一次。最早下一沿交付，无直通，最后一路交付的同沿允许接受新词。
- 一个 W 位词和 N 个待确认位。任一路持续停顿都会阻止下一词进入。存在 `ready_out` 到 `ready_in` 的组合路径，不能接成组合环；不适用于跨域，也不支持跳过慢接收端。

公开两路判据和故障输入由第 109 阶段先行冻结于 `34ab79f4`。再用命令派发和测量值成组的独立事务参考，对照原双路分发与参数化版本，核对每路接受、交付、复位取消和排空。只按已验证参数标注覆盖，额外配置仍可例化。

## 两类调用与完整复跑

[派发](dispatch.xum)将轮询选中的指令与独立到达的参数配对，结果送执行单元及日志端。对照[原来的两路输出模块](../stage97/components/state/dispatch.xum)。[测量成组](sample_group.xum)把 N 路传感值组成一条记录，独立交付给 N 个消费者。对照[顶层显式记账](inline/sample_group.xum)。两类使用不同的公开事务参考，不新增独立作答样本。

用开发版程序和带 LLVM ORC 的同修订程序，Python 3.11+、Yosys 0.52 与 Icarus 12.0。默认构建和 ORC 构建分别放在两个目录。单独调用的样例及[测试入口](__main__.py)从仓库根运行：

```sh
d=experiments/stage108
target/release/xumi "$d/dispatch.xum" --library-root "$d/lib" \
  --library-root experiments/stage97/components/lib --emit sv
target/release/xumi "$d/sample_group.xum" --library-root "$d/lib" \
  --library-root experiments/stage97/additions/scatter/lib --emit sv
cargo build --locked --features llvm-orc --bin xumi --target-dir target/stage108-orc
python3 -m experiments.stage108 --compiler target/release/xumi \
  --orc target/stage108-orc/debug/xumi > target/broadcast.json
cmp "$d/results.json" target/broadcast.json
```

`--library-root` 可另指向带同一 `broadcast` 的正式标准库根；测试只替换待考察的导入和库根，保持原有试用依赖和同一独立预期。首次同步复位前无握手判定。从首个复位沿后开始核对，其余每拍都查沿前、沿后。最宽样本有 425 位输出，ORC 返回 `E_TARGET`，解释器和四种硬件输出仍独立验证。看[逐档结果](results.json)时，区分测量输入字宽和分发的整组位宽。

## 检查修改和归零的代价

```sh
python3 -m experiments.stage108.edits target/release/xumi > target/broadcast-edits.json
cmp experiments/stage108/edits.json target/broadcast-edits.json
python3 -m experiments.stage108.masking target/release/xumi > target/broadcast-masks.json
cmp experiments/stage108/masking.json target/broadcast-masks.json
```

[编辑回放](edits.py)在临时副本中修改调用、参数和库实现；[归零对照](masking.py)在收卷后用新的定向输入复查两份独立设计，不改变冻结源码。只在边界归零的变体必须连同相应的外部使能一起使用，不能单独替换公共组件。[完整决定](../../docs/stage-108.md)另列[合并、过滤与变宽](combine/README.md)和[跨域重启](cdc/README.md)的复测入口。
