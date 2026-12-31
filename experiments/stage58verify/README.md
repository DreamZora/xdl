# 58b　多路同步流水的逐级验证

`pipeline` 仅扩展物理绑定声明。普通 Xumi 模块仍定义行为。例见[工程包](../../examples/stage58/local/package.toml)与[两路同步寄存器](../../examples/stage58/local/TagPipe.xum)。

[声明检查](../../xumi_tools/bind/schema.py)要求每个输出有独立输入、等宽数据和能放入该位宽的非负复位值。各路共享时钟边沿、同步复位与可选的高有效使能。复位优先，所有级按各自通道的复位值同步写入。没有复位时，每个有效使能沿推进一级，其余沿保持。`latency` 按推进沿计数，至少为 1。总状态位数 `state_bits` 必须等于各路输出位宽之和乘以 `latency`，最大 65,536 位。

[静态检查](../../xumi_tools/bind/contract.py)从输出沿直接引用反向追到输入，逐级核对位宽、时钟域、复位值、更新来源和保持分支。拒绝共享状态、旁路、别名、额外状态、跨路与错拍。原有 `register` 保留单路一级限制。

## 从仓库根复测

需要 Python 3.11+、当前 release 编译器、Icarus 与 vvp。仅对可信模型启用 `--verify`。每次采用新输出目录。

```sh
cargo build --locked --release --bin xumi
python3 -m unittest discover -s experiments/stage58verify -t .
out=$(mktemp -d)
for top in Tagged Falling; do
    python3 -m xumi_tools bind "examples/stage58/$top.xum" \
        --compiler target/release/xumi --extension examples/stage58/local \
        --device lab --out "$out/$top" --verify
done
```

[叶级检查](../../xumi_tools/bind/verify.py)枚举旧状态位、复位、可选使能和各路新数据，共计最多 16 位。超过上限报 `E_SIM`，不降为抽测。验证成功时 `binding.json` 中的 `verification.cases` 只计旧状态和输入组合。每组先复位，再按最早输入优先的顺序逐级装入指定历史，尝试一次转移。即使该次复位或暂停，随后也再推进 `latency - 1` 次，将更新后的内部各级送到输出。首次复位前允许未知初态，复位后在每次有效沿前后、停在有效电平改变数据与控制时以及反向沿后，都核对独立位队列、原始 Xumi 生成的 Verilog 和物理模型。

| 试例 | 全部旧状态 | 输入组合 | 实测通过 |
| --- | ---: | ---: | ---: |
| 上升沿双路各 1 位，共两级，有使能 | 16 | 16 | 256 |
| 下降沿 2 位，共三级，低有效复位，无使能 | 64 | 8 | 512 |
| 单测中 1 位和 2 位两路，共两级，声明顺序不同 | 64 | 32 | 2,048 |

[专项测试](test_pipeline.py)另核对 11 处实际 Xumi 修改均被原生入口和 Python 工具拒绝。模型只在暂停时暗改第一级，或使能关闭时漏复位第一级，错误都要等下次推进才可见。另测异步复位偏差，以及逻辑与物理模型同时偏离声明时独立判据能否拒绝。验收范围是声明允许的状态和转移，不能证明任意外部模型没有隐藏状态，也不核对综合重排、引脚身份、器件时序或实板。
