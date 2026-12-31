# 54e　独立接入工程内的条件交织器

[Braid 工程和扩展包](../examples/stage54local)在 `9f8a1f95` 单独提交。作者未参与接口设计，按[首版合同](stage-54contract.md)、[绑定说明](stage-54bind.md)、[阶段计划](stage-54.md)和公开示例接入。只调用公开命令，未读取通用工具内部实现。这个工程没有要求改动编译器、解释器、分发器、标准库或绑定工具。

## 行为与引脚

两个 4 位输入 `a`、`b` 交织成 8 位 `y`。`swap=0` 时，`a[i]` 到 `y[2i]`，`b[i]` 到 `y[2i+1]`。`swap=1` 时对调。无时钟、状态或额外延迟。普通 [Interleave.xum](../examples/stage54local/loom/Interleave.xum) 逐对拼接。[物理实现](../examples/stage54local/loom/LaneSwitch.v)只在两条总线间切换，交织和位序由[包内接线](../examples/stage54local/loom/package.toml)完成。物理通道零对应最高一对位。

| 物理口 | 从物理位 0 开始的逻辑连接 |
| --- | --- |
| P、Q | 分别接 first、second 的第 3、2、1、0 位 |
| S | flip |
| D | result 的第 6、4、2、0 位 |
| E | result 的第 7、5、3、1 位 |

## 首次结果与复测

首次使用 `target/p54/rs/release/xumi`（SHA-256 前缀 `a3d660f4b5bf`）直接编译 Verilog，解释 `a=3, b=0, swap=0` 得到 `y=5`。首次自动和指定绑定各通过 512 组叶输入。首次调换 P、Q 用于故障注入，`--verify` 按预期以退出码 2 拒绝，定位到 `Braid.weave` 的 `case=2`，预期 `00000010`，实际 `00000001`。正常接入没有出现需要修复的问题。随后切换到支持源图的发布候选（`d513583644ba`），未更改包与调用源码。

[完整实测](../experiments/stage54local/results.json)用同一候选编译、解释和绑定。独立预期按每个输入置位的位置计算，输出位置为 `2 × 输入位号 + (输入序号 XOR swap)`。输入序号分别为 0、1。按 `{swap,b,a}` 从 0 数到 511，逐项比较全部 8 位，未知位直接判错。

| 路径 | 覆盖 | 结果 |
| --- | --- | --- |
| 无包清单的普通 Xumi | 调用处别名 Lanes、Alternate，分别只带三个 Xumi 源文件，禁止 PATH 查找 | 两次解释各 512/512，原始 Verilog 用 Icarus 各 512/512 |
| 自动选择、显式选择 | 两个别名分别走两种选择 | 四组均选中 loom.local.weave，叶验证、绑定后顶层、综合后顶层各 512/512 |
| Yosys 层次综合 | 从 Braid.weave 逐层核对到 LaneSwitch | 每组一个实际叶，17 个引脚位全部相符，内部 8 个一位多路选择器 |
| 等宽错接 | 仅在临时包中交换 P、Q，保持端口覆盖与位宽 | 开启验证时拒绝。另行关闭验证生成的静态产物标为 not_run，综合前后各有 480/512 个错误 |

独立激励的第一处错接差异为 `a=1, b=0, swap=0`，预期 1，实际 2。它与工具自身的叶验证采用不同的遍历顺序。两路相等时无法观察错接，只有这 32 组结果一致。上述证据仅覆盖数字模型和通用逻辑综合，未做器件映射、布线、时序或实板验证。

## 从仓库根复测

使用 Python 3.11+、Icarus Verilog（含 vvp）和 Yosys。按本地环境配置 PATH。完整[复测程序](../experiments/stage54local/__main__.py)为每条路径新建临时目录。需要另存结果时加 `--json target/stage54local.json`。

~~~sh
cargo build --release --locked --bin xumi
python3 -m experiments.stage54local --compiler target/release/xumi
~~~

只查看一次绑定的模型、实际接线和锁，可执行下列命令。去掉 `--select loom.local.weave` 并换用新输出目录即可验证自动选择。

~~~sh
out=$(mktemp -d)
python3 -m xumi_tools bind examples/stage54local/Braid.xum \
  --compiler target/release/xumi --extension examples/stage54local/loom \
  --device loom4 --select loom.local.weave --verify --out "$out/selected"
~~~
