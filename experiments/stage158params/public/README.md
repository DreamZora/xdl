# 可为零的间隔与附加像素

两个工程各有一个可为零的计数和一个静态开关。旧版用两个正整数表达：计数加一，开关用 1、2。候选应能直接传 0 和布尔值，切换配置只改变展开结果，不增加运行时选择器。分别对照相同计数下的两个开关值、相同开关下的 0、1、3。

## 可独立复现的基线

- [通信请求限速](encoded/pacer.xum)：`INTERVAL=4, LEVEL=2` 表示接受一次低有效请求后忽略接下来的三个时钟沿，不论期间请求是否有效。同步高复位优先，沿后 `accepted` 显示本次是否接受。`INTERVAL=1` 没有间隔，允许连续接受。对照按上次接受的绝对拍号判断，而非倒数寄存器。把接受条件反相，第 2 拍沿后应为 1、实为 0。
- [灰度盒式滤波求和](encoded/box_sum.xum)：行输入从低端起有四个字节。只要采样，就把第一个像素和随后 `TAPS - 1` 个邻居之和存入 10 位寄存器。`FILM=2` 先将每个亮度值换成 255 减原值；未采样时保持，同步高复位优先。对照直接按整数求和。第 2 拍送入 1、7、63、129，四项原图应得 200，负片应得 820；把总和误换为 0 必须在此拍沿后发现。另查 0、1020 两个边界。附加数为 0 时只使用首项，循环不展开；附加数大于 3 违反输入范围。

从仓库根试低有效、间隔三拍的正整数写法。程序指向第 156 阶段 `4a0af7b5` 的普通构建。

```sh
d=experiments/stage158params/public
"$BASE" "$d/encoded/pacer.xum" -P INTERVAL=4 -P LEVEL=2 --sim - <<'JSON'
{"inputs":{"rst":1,"request":0},"expect":{"accepted":0}}
{"inputs":{"rst":0,"request":0},"expect":{"accepted":1}}
{"inputs":{"rst":0,"request":0},"expect":{"accepted":0}}
JSON
```

## 核对每个配置

以下[宿主复测](__main__.py)使用 Python 3.10+、Linux bubblewrap、ldd、readelf、Icarus 12、vvp 与 Yosys 0.52。`OLDJIT` 为同修订的静态 ORC 构建。仅向隔离进程提供所选程序、必需的动态库、设计和激励；故障草稿用 V1 内存覆盖。宿主另对比 CLI 与会话导出的四份硬件产物。

```sh
python3 -m experiments.stage158params.public "$BASE" --simulation-only
python3 -m experiments.stage158params.public "$OLDJIT" --jit > target/base158.jsonl
cmp experiments/stage158params/public/baseline.jsonl target/base158.jsonl
```

[基线结果](baseline.jsonl)：12 档，每档 129 拍，从复位开始，共 257 个沿前及沿后观察。按[独立预期](oracle.py)逐项比较解释器、ORC 的冷构建、热重放、同宽故障首差与撤回。双 RTL 单独解析，字级与门级 RTLIL 分别读回；四种输出各在综合前后独立核对，共 96 条硬件回放。成本按 Yosys 通用单比特网表 `synth -flatten -noabc` 统计，深度是组合单元级数，不表示器件频率。零间隔的计数位被消去；仅取首个像素时常零的高两位同样不占触发器。

## 直接配置计数和开关

[限速器](typed/pacer.xum)以 `GAP: nat = 0` 表示默认无间隔，`ACTIVE_LOW: bool = false` 表示默认高有效。[滤波器](typed/box_sum.xum)以 `EXTRA: nat = 0` 表示只取首项，`NEGATIVE: bool = false` 表示默认原图。调用方不用为计数加一，模块内不用还原计数、约束开关的数字范围或记住哪个数字代表打开。灰度邻域受输入行宽限制，`where EXTRA <= 3` 仍保留。

```sh
d=experiments/stage158params/public
x=target/release/xumi
"$x" "$d/typed/pacer.xum" -P GAP=3 -P ACTIVE_LOW=true --emit sv
"$x" "$d/typed/box_sum.xum" -P EXTRA=0 -P NEGATIVE=true --sim - <<'JSON'
{"inputs":{"rst":1,"sample":1,"pixels":0},"expect":{"intensity":0}}
{"inputs":{"rst":0,"sample":1,"pixels":2168391425},"expect":{"intensity":254}}
JSON
```

第二条命令只取最低字节 1，沿后应得 254。`-P ACTIVE_LOW=1` 或 `-P GAP=false` 应报 `E_PARAM`；`-P EXTRA=4` 应报 `E_CONSTRAINT`。

复测两种写法用 `python3 -m experiments.stage158params.public "$jit" --typed --jit`，其中 `jit` 为候选 ORC 程序。脚本在同一进程交替切换六个配置，故意混用两种参数类型并恢复首个合法配置，逐项对比冷进程产物、轨迹、IR 与签名中的参数值和 JSON 类型。只验解释器可省略 `--jit`。加 `--simulation-only` 跳过外部综合和硬件回放。

## 两种参数表达是否改变硬件

修订 `f3853e8d`，普通与动态 LLVM 21.1.8 ORC 调试程序，Icarus 12.0、Yosys 0.52。两套程序分别执行以下命令；`x`、`jit` 指向各自的 `xumi`。

```sh
python3 -m experiments.stage158params.public "$x" --typed --simulation-only
python3 -m experiments.stage158params.public "$jit" --typed --jit > target/pairs158.jsonl
cmp experiments/stage158params/public/results.jsonl target/pairs158.jsonl
```

[12 档对照](results.jsonl)中 `params` 和 `typed` 分别记录原编码与直接传参。每档两种写法的首差、声明状态、四种输出各自综合成本均相同，故每对只列一份共同结果；这些字段也与旧程序基线逐项一致。每种写法每个引擎都按独立模型验了 1,548 拍。故障均在第 2 拍沿后检出，撤回后恢复。两种写法共 192 条硬件回放分别核对 257 个观察时刻。两份工程切换配置后，V1 与冷构建一致；把 `false` 改成 0 或把计数 0 改成 `false` 都拒绝，改回合法输入后重新通过。

- 同一输出格式内没有因改用 `nat`、`bool` 增加单元或组合级数。结构成本仍取决于配置：低有效请求在零间隔时有 1 位触发器和 1 个反相器，间隔 3 拍时有 3 位触发器、10 个组合单元和 4 级组合路径。
- 不同输出格式的成本不能混用。间隔 1 拍时，双 RTL 与字级 RTLIL 综合后仅余 1 位触发器，门级 RTLIL 为 2 位。四像素负片求和的两种 RTL 与字级 RTLIL 均有 158 个组合单元，门级 RTLIL 为 106 个；四者均为 10 位触发器和 16 级组合路径。原编码也有这些差异。
- 每个工程只改模块头、约束和静态条件这三处，更新表达式、寄存器和引脚保持原样。直接编码适合“可选多少个”“是否开启”；若参数本来就表示最少一项的总数，保留 `pos` 可直接拒绝零。
