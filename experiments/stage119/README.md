# R 路并行读，共用一次掩码写

[双读示例](read_pair.xum)导入正式库 `std.memory`。从仓库根运行：

```sh
d=experiments/stage119
target/release/xumi "$d/read_pair.xum" --library-root stdlib --sim "$d/read_pair.jsonl"
```

- `memory.multi_read[R = 2, W = 8, D = 4, POLICY = 1]` 由 R 个深 D、宽 W 的独立副本组成。地址宽 A=`$uint_bits(D - 1)`，正整数 R、W、D；A 由 D 推导。第 i 路使能 `re[i]`、地址 `raddr[(i+1)A-1:iA]`、读数 `q[(i+1)W-1:iW]`，这里下标是位号，零路放低位。每个启用的读在同一上升沿采样，沿后独立更新，停读保持前一个结果。
- 非复位沿 `we` 有效且地址合法时，所有副本同时接受同一笔写入，只有 `mask` 为 1 的位改为 `wdata` 对应位。越界写忽略，越界读零。未初始化的存储位未知。同步高复位沿清全部读输出并禁止写，保留表中原值。
- 同址读写时 POLICY=1 返回旧字，POLICY=2 返回合并后新字。后者按读使能锁存掩码和写数据，不增加读周期。每路使用 W 位注册读输出，读新时另需 2W 位旁路状态。逻辑上是一份 W×D 表，实际声明 R 份存储；硬件能否映射成块 RAM 取决于目标和实现方式。
- 只接受一个时钟和一个写者；仲裁或跨时钟所有权交接必须在调用方显式完成。不同域的同步器不能直接充当多位地址与数据的原子交接。

## 用同一组引脚在两种结构间选择

- [bank](bank.xum) 保留冻结时的 `trial.memory` 和[复制式多读表](lib/trial/multi_read.xum)。增加一路读口就增加一次独立的同步读，写入广播给所有读副本。字级 RTLIL 在 HX8K 上的真实映射和延迟见[器件回放](device/README.md)。
- [registers](registers.xum) 保留一份触发器表，每路独立译码。为了在复位沿保留表内容，`rst` 作为普通控制引脚进入无复位域，只让输出清零并禁止写入。引脚行为一致，但域合同不同，不能直接替换父模块中要求复位域匹配的子实例。使用 `--events --known-bits` 检查上电与首次写满之前的位。
- [dual_client](dual_client.xum) 给两个写者共享一个写槽。请求者保持请求、地址、数据和掩码直至沿前获得授权；每个非复位沿最多接受一笔，同址与异址都仲裁。两端持续竞争时，优先尚未被服务的一端。复位沿不接受业务，丢弃本轮请求并恢复 A 优先。没有在仲裁器内排队。
- [unsafe_clock](unsafe_clock.xum) 故意将另一时钟域的控制直接接到写使能。新设计须先在两个域间完成完整命令的交接，例如使用[异步 FIFO](../../examples/storage/async_fifo.xum)，再在目的域仲裁。

以下命令均从仓库根执行，需默认 release、Python 3.11+、Yosys、Icarus 和 vvp。测试使用 `90e451d3` 的编译器和 `51604fff` 的候选源文件；[结构差异](../../docs/stage-119.md)另用具备 `diff` 的开发程序。

```sh
set -e
cargo build --locked --release --bin xumi
xumi=target/release/xumi
out=$(mktemp -d)
python3 -m experiments.stage119 --compiler "$xumi" > "$out/tables.json"
cmp experiments/stage119/results.json "$out/tables.json"
python3 -m experiments.stage119.clients --compiler "$xumi" > "$out/clients.json"
cmp experiments/stage119/clients/results.json "$out/clients.json"
```

[逐位预期](oracle.py)只维护一张表。先观察复位禁止写入后的未知位，再检查按位写、停读时写同一地址、改变读口编号、越界和复位后重新读遍全部行。每条轨迹交给两个 Xumi 实现的解释器和四种硬件输出；硬件首个沿前状态没有采样，之后每拍分别核对沿前和沿后。新工程选型见[实测和取舍](../../docs/stage-119.md)。

## 正式库复验

从仓库根运行。前两项使用上面的工具；大表的[HX8K 验证](device/README.md#从仓库根复测)另需 nextpnr-ice40 和 IceStorm。测试只在临时副本中换导入键和根，原始输入与独立判据保持一致。

```sh
set -e
xumi=target/release/xumi
out=$(mktemp -d)
python3 -m experiments.stage119 --compiler "$xumi" --library-root stdlib > "$out/tables.json"
cmp experiments/stage119/results.json "$out/tables.json"
python3 -m experiments.stage119.clients --compiler "$xumi" --standard stdlib > "$out/clients.json"
cmp experiments/stage119/clients/results.json "$out/clients.json"
python3 -m experiments.stage119.device --compiler "$xumi" --standard stdlib --out "$out/device"
cmp experiments/stage119/device/results.json "$out/device/results.json"
```
