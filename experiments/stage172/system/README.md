# 双探头：授权采集，整组交付

主机发出一条带标签的采集命令，独立时钟域同时锁存温度和电压。每个探头返回一组：标签、读数低字节、读数高字节。组头最高位为 0 表示温度，1 表示电压。用同一个 [SV 接收端](receiver/README.md) 分别接入固定配置和下游可改参的校验模块。

| 配置 | 唯一允许的主机和地址 | 主机周期 : 探头周期 | 发布结果 |
| --- | --- | --- | --- |
| [red](red.toml) | 主机 1、0x54 | 2 : 5 | 字节和的低 8 位 |
| [blue](blue.toml) | 主机 0、0xa4 | 5 : 2 | 字节异或 |

`clk` 上升沿前的 `req & ready` 表示接收，`denied` 为 1 时在本地拒绝。主机身份须由可信上游提供。`sense_clk` 上升沿前的 `capture` 才是实际采集。在主机域，`active & take` 时接收一个字节，同时有 `tail` 则沿后 `pulse` 拉高一拍，`code` 更新。同步高复位必须同时拉高到两侧都见过有效沿；复位沿不算握手。

## 生成并交付

从仓库根运行。回程从标准根使用 [stream.group_arbiter](../../../stdlib/std/stream/group_arbiter.xum)，从显式工程库使用 [io.handoff.mailbox](../../stage167/lib/io/mailbox.xum)。选择 [回程链](replies.json) 后应查到 3 位分组仲裁状态和 25 位邮箱状态。

```sh
set -eu
x=target/release/xumi
d=experiments/stage172/system
out=$(mktemp -d)
set -- --library-root experiments/stage167/lib --library-root stdlib
"$x" wiring plan "$d/replies.json" "$@"
"$x" wiring emit "$d/replies.json" chain "$@" > "$out/replies.xum"
"$x" wiring check "$d/replies.json" "$out/replies.xum" "$@"
set -- "$@" --lib "$d/burst.xum" --lib "$out/replies.xum"
for cfg in red blue; do
    mkdir "$out/$cfg"
    top="$out/$cfg/sampler.xum"
    "$x" expand "$d/sampler.xum.in" --config "$d/$cfg.toml" -o "$top" "$@"
    "$x" wiring check "$d/probes.json" "$top" "$@"
    "$x" "$top" "$@" --emit sv -o "$out/$cfg.sv"
done
"$x" "$out/red/sampler.xum" "$@" --events "$d/short.jsonl"
cp "$d/station.sv" "$d/station_tb.sv" "$d/receiver/receiver.sv" "$d/red.vec" "$d/blue.vec" "$out/"
ip="$d/receiver/digest.xum"
"$x" export "$ip" --format sv -P PARITY=false --example "$d/receiver/tb.sv" --out "$out/red_ip"
"$x" export "$ip" --format sv -P PARITY=true --example "$d/receiver/tb.sv" --out "$out/blue_ip"
"$x" export "$ip" --format sv --parametric --example "$d/receiver/tb.sv" --out "$out/ip"
```

[短测](short.jsonl) 先用同相沿复验首笔延迟；92 个电平事件中首行只设初值，检查其余 91 个。将 `$out` 下的 `*.sv`、`*.vec` 和三个 IP 目录交给下游。两个配置的采集顶层都叫 `sampler`，每次只选一个。

## 下游只用 SV 和测试向量

在交付目录运行。前两次用固定版，后两次共用同一份 `ip/design.sv`。只有改参版用 `BLUE` 宏切换到异或校验。

```sh
set -eu
sim=$(mktemp -d)
check() {
    cfg=$1; pkg=$2; shift 2
    iverilog -g2012 "$@" -s tb -o "$sim/run" "$cfg.sv" "$pkg/design.sv" receiver.sv station.sv station_tb.sv
    vvp "$sim/run" "+vectors=$cfg.vec"
}
check red red_ip
check blue blue_ip
check red ip -DPARAMETRIC
check blue ip -DPARAMETRIC -DBLUE
```

[测试台](station_tb.sv) 应依次打印 `PASS 979`、`PASS 1119`、`PASS 979`、`PASS 1119`。向量第一行是事件对数，随后每行给出十进制时刻、十六进制输入、沿前与沿后预期；按 [station.sv](station.sv) 声明顺序从高位到低位打包。先将双钟拉低，等输入稳定，再施加两个时钟位。第一次复位前不检查输出。

## 复现扩展、错接和重构

- **原版**：生成时的两个 `--lib` 分别用 [original/burst.xum](original/burst.xum)、[hand/replies.xum](hand/replies.xum)，接收用 [原 red](original/red.vec)、[原 blue](original/blue.vec) 向量。原版只交付标签和低字节，不用扩展版短测。预期 `PASS 835`、`PASS 939`。
- **扩展**：只把发送模块换成 [burst.xum](burst.xum)，保留手写回程，改用新向量。两个实例一起扩展，尾项变为高字节。**重构**：仅将手写回程换成 `wiring emit` 的结果；激励、预期和调用方不变。
- **错接**：在临时目录用下列命令互换两个 16 位输入。展开合法，来源合同应先在 `sampler.heat.reading` 拒绝。即使跳过来源检查，第 34 事件 `payload` 也应报期望 16、实际 201。恢复原模板后重新展开和复验。使用生成步骤中的 `x`、`d` 和 `out`，另需 GNU patch。

```sh
set -eu
mkdir "$out/fault"
cp "$d/sampler.xum.in" "$out/fault/"
patch -d "$out/fault" -p0 < "$d/swapped.patch"
set -- --library-root experiments/stage167/lib --lib "$d/burst.xum" --lib "$d/hand/replies.xum"
top="$out/fault/sampler.xum"
build() {
    "$x" expand "$out/fault/sampler.xum.in" --root "$out/fault" --config "$d/red.toml" -o "$top" "$@"
}
build "$@"
if "$x" wiring check "$d/probes.json" "$top" "$@"; then exit 1; fi
if "$x" "$top" "$@" --events "$d/short.jsonl"; then exit 1; fi
cp "$d/sampler.xum.in" "$out/fault/"
build "$@"
"$x" wiring check "$d/probes.json" "$top" "$@"
"$x" "$top" "$@" --events "$d/short.jsonl"
```

## 两套解包程序联合复验

宿主机使用 Linux x86-64、Python 3.10+、bubblewrap、Icarus 12、vvp 和 Yosys 0.52，工具布局见[下游隔离环境](../../stage170/README.md#从两套解包程序复测)。从仓库根执行，`x`、`jit` 分别指向同修订的普通版和静态 ORC 版。

```sh
python3 -B -m experiments.stage172.system "$x" --jit "$jit" > "$out/system.json"
cmp "$out/system.json" experiments/stage172/system/results.json
```

[宿主脚本](__main__.py) 将输入与程序放进无仓库、无 Python 的环境。两套程序分别生成、检查、仿真，输出一致后再用外部工具回放。下游只挂载工具、设计和对应测试台。[独立模型](oracle.py) 不读设计或编译器输出；[实际事务核对](vectors.py) 用引脚重建发放、执行、阻塞、取消及交付。完整结果及预算见[系统报告](../../../docs/stage-172-system.md)。
