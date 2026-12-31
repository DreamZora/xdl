# 58　把多路同步流水线绑定到物理单元

[工程包](../examples/stage58/local/package.toml)把数据和标签同时延迟两个有效沿。逻辑写在普通 [TagPipe.xum](../examples/stage58/local/TagPipe.xum) 中，外部实现用 [LabTagged.v](../examples/stage58/local/LabTagged.v)。`pipeline` 是扩展清单中描述行为的取值。Xumi 沿用原有 `sync`、`reg` 和 `next`，不加关键字，不改变生成的时钟或自动插拍。

## 直接使用

从仓库根执行 `cargo build --locked --release --bin xumi`。下面只用一个程序，先制锁再查绑定、输出双 RTL 和运行逻辑仿真。

```sh
dir=examples/stage58/local
out=$(mktemp -d)
set -- --extension "$dir"
target/release/xumi "$@" --emit extension-lock -o "$out/local.lock"
set -- examples/stage58/Tagged.xum "$@" --extension-lock "$out/local.lock" --device lab
target/release/xumi "$@" --emit binding -o "$out/tagged.json"
target/release/xumi "$@" --emit sv -o "$out/tagged.sv"
target/release/xumi "$@" --emit v -o "$out/tagged.v"
target/release/xumi "$@" --sim - <<'EOF'
{"inputs":{"rst":1,"ce":0,"d":0,"tag":0},"expect":{"q":0,"tag_q":1}}
{"inputs":{"rst":0,"ce":1,"d":1,"tag":0},"expect":{"q":0,"tag_q":1}}
{"inputs":{"rst":0,"ce":0,"d":0,"tag":1},"expect":{"q":0,"tag_q":1}}
{"inputs":{"rst":0,"ce":1,"d":0,"tag":1},"expect":{"q":1,"tag_q":0}}
EOF
```

第 1 拍即使暂停也复位。第 2 拍采样的数据和标签在第 4 拍一起出现。第 3 拍关使能，整条流水线停住。默认解释器与另建的 LLVM 21 版 `--engine orc` 均通过这四拍。指定器件只会额外校验映射，仿真仍执行 Xumi 行为。生成物理 RTL 时由下游提供实现，外部模型的数字行为和网表需另验。

## 绑定约定

在原有 [bindings 项](stage-54bind.md)声明 `latency = 2` 和 `state_bits = 4`，行为部分如下。

```toml
[bindings.pair.behavior]
kind = "pipeline"
clock = "clk"
edge = "rising"
reset = "rst"
polarity = "high"
priority = "reset"
enable = "ce"
lanes = { q = { data = "d", reset_value = 0 }, tag_q = { data = "tag", reset_value = 1 } }
```

- `lanes` 的键覆盖全部逻辑输出，值指定对应的独立等宽数据输入和能装入该位宽的非负复位值。不同通道可有不同位宽。时钟、复位和使能均使用独立的一位输入。
- 共用上升沿或下降沿。复位为高有效或低有效的同步复位，优先于可选的高有效使能。复位时各级都装入各自通道的复位值。其余时候每个允许推进的沿只移动一级，所有级同时采样旧值。
- 延迟按推进沿计，包括采样输入的那个沿。每路延迟相同，至少一级。状态位数等于所有输出位宽之和乘以延迟，至多 65,536 位。旧的 `register` 仍是单路一级。
- [Rust](../src/extensions/contract.rs) `36efe4f1` 与 [Python](../xumi_tools/bind/contract.py) `aedf5474` 从每个输出沿直接引用逐级反查，直到声明的数据输入。每个寄存器必须恰好使用一次。拒绝共用状态、旁路、额外寄存器、错误保持、跨域和错拍。不同延迟、独立控制、寄存级间运算或无复位流水可继续直接写 Xumi，不能用这个声明代替检查。

## 证据与边界

[检查器与反例](../experiments/stage58verify/README.md) `fbef613d` 使用独立移位历史。旧状态与非时钟输入合计至多 16 位才运行 `--verify` 穷举，超限报错。两级双路、下降沿三级、异宽双路分别通过 256、512、2,048 组转移，11 处错误 Xumi 修改均被两端拒绝。

[独立工程核验](stage-58eda.md) `e219b2e1` 覆盖 16,392 个输入事件，检查逻辑与物理双 RTL 和综合网表。七组物理变体中六组在数字回放出错，另一组同时调换输入、输出和复位编码，功能仍一致。七组均由独立逐位接线检查检出。没有测量具体器件的最小时钟周期。

```sh
python3 -m unittest discover -s experiments/stage58verify -t .
python3 -m experiments.stage58 --compiler target/release/xumi --compare
```
