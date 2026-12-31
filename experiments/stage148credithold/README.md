# 押金核销与器材借还

[判据](plan.md)　·　[第四轮任务](TASK.md)

从仓库根运行下面命令，在宿主机用 Python 3.10+ 的绝对序号模型产生三个槽的逐拍观察。Xumi 解释与仿真本身只需要 `xumi` 和源文件、激励。

```sh
python3 -B -c 'from experiments.stage148credithold.oracle import generate; import json; print(*map(json.dumps,generate(3,5)[0]),sep="\n")' |
  target/release/xumi experiments/stage148credithold/plain/receipt.xum --sim -
```

`room & lodge` 预留一项，`issued` 是本次分配的标签，无分配时为零。`reply` 返回标签、金额与标志，只有先前预留且尚未收到回执的标签可写，拒绝时 `rejected=1`。沿前 `valid & pay` 核销最早一项；满槽核销可同沿替换。未展示时输出为零。首沿复位，后续每个复位沿取消所有在途项，发放序号重新从零开始。外部不得把旧请求的回执送到复位后重用的编号。

## 两种实现的逐拍对照

[前 12 拍](short.jsonl)中，第 6～8 拍按标签 2、1、0 返回金额相同、标志不同的三份回执。第 10 拍核销 0 并重用该标签，旧标签的重复回执不能写入。直接运行不需要宿主脚本：

```sh
x=target/release/xumi
d=experiments/stage148credithold
"$x" "$d/library/receipt.xum" --library-root experiments/stage148credit/lib --sim "$d/short.jsonl"
```

[完整验收](__main__.py)使用 Linux x86-64、bubblewrap、Python 3.10+、Icarus Verilog、vvp 和 Yosys。程序置于无仓库与 Python 的隔离环境，外部工具只重放实际生成的硬件。指定 `--jit` 时须给出静态 ORC 程序。只测仿真及错误恢复可加 `--simulation-only`。

```sh
jit=target/static-orc/x86_64-unknown-linux-gnu/release/xumi
python3 -B -m experiments.stage148credithold "$x" --jit "$jit"
# 收录后复验 std.stream：仅将临时副本的导入改为 import std.stream as credit
python3 -B -m experiments.stage148credithold "$x" --jit "$jit" --std stdlib
```

[试用根结果](results.jsonl)共 26 行：押金题、器材站原版、修改稿各有两种写法 × 四组配置，另两行是公开的默认配置。硬件列记录各输出格式的触发器位、组合单元和最长组合级数。隐藏检查、成本和适用边界见[报告](../../docs/stage-148-credit-hold.md)。
