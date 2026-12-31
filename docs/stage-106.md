# 第 106 阶段：成组检查方向接口，追到中间量的来源

在两个同宽通道之间，交换数据、有效位和反向就绪仍可能通过编译。**原样相连的方向接口用 `links` 指定整组去向；额外加工过的信号用 `checks` 指定表达式。** 两者都是[可选接线工具](../xumi_tools/wiring/check.py)的检查规则，不改 Xumi 源码，也不自动连接端口。普通工程仍可只用一个 `xumi` 编译和仿真。

## 四组连接覆盖十二个接收端

[双路工程](../experiments/stage106/ports/pair.xum)的左路经过寄存级 x 到 north，右路经过 y 到 south。把下面的[接线合同](../experiments/stage106/ports/pair.json)与工程一同保存：

```json
{
  "top": "pair",
  "links": {
    "pair": [
      ["left", "x.a"],
      ["right", "y.a"],
      ["x.b", "north"],
      ["y.b", "south"]
    ]
  }
}
```

```sh
d=experiments/stage106/ports
f=experiments/stage91/composition/fixture
python3 -m xumi_tools wiring check "$d/pair.json" "$d/pair.xum" \
  --library-root "$f/blocks" --library-root "$f/storage" --compiler target/release/xumi
```

- `links` 的每个键是接线所在的完整实例路径。每对按数据流方向写：左端是本模块的 `sink` 或直接子实例的 `source`，右端相反。可写[展开坐标](../experiments/stage106/pipeline.json)，如 `["u[0].b", "u[1].a"]`。
- 以编译器给出的字段路径、类型、位宽和方向配对，字段名集合必须相同。两端接口在各自模块内定义，接口类型名不必相同。反向字段自动倒查，例如 `["left", "x.a"]` 既查 `x.a.data` 和 `x.a.valid`，也查 `left.ready` 来自 `x.a.ready`。不会根据字段名猜测协议。
- 成功报告的 `checked` 以接收端为键，`references` 给出直接引用，`through` 展开中间 `let` 的定义和引用。可以混用[逐字段检查](stage-92-wiring.md)，同一接收端不要重复指定。使用 `complete` 时，未作为接收端列出的其他端口仍需逐项登记。
- 成组检查只对照**当前**两端；要固定外部接口总宽、端口清单或声明顺序时，另保留独立的签名与引脚基线。即使两端都是 4 位，`sint[4]` 与 `uint[4]` 间的显式重解也不是原样连接，须像[重解测试](../experiments/stage106/test_signed.py)那样逐字段检查。

## 接线中带逻辑时，如何避免漏掉来源

[双工位工程](stage-93-boundary.md#新工程中会漏掉什么)里，西侧结清条件是 `let clear_west = west.ack | ack_all`。只查 `item.ack` 接到 `clear_west`，即使列齐所有端口，仍会漏掉 `clear_west` 误读东侧的故障。

在原有表达式外包一层 `origin`，就能从端口一路查到局部组合逻辑的输入：

```json
{
  "top": "inspection",
  "checks": {
    "inspection.right.item.ack": ["input", 1, ["origin", ["|", "west.ack", "ack_all"]]]
  }
}
```

```sh
d=experiments/stage93/boundary/fresh
python3 -m xumi_tools wiring check experiments/stage106/inspection.json \
  "$d/inspection.xum" --library-root "$d/lib" --compiler target/release/xumi
```

[回归](../experiments/stage106/test_links.py)把 `west.ack` 改为 `east.ack`。省去西侧 `bind` 的原合同 32 项仍通过，独立回放到第 5 拍才发现 `west_saved` 应为 2、实得 3。新合同报 `E_WIRING`，从第 19 行的实参追至 `inspection.xum:13:31–34`，列出预期与实际工位。再插入两个等价别名可通过，原样撤销后恢复初始报告。

`origin` 和 `links` 仅穿透当前调用域的局部组合绑定。遇到寄存器或子实例输出即停止；要继续核对子实例内部或下一拍逻辑，另用 `drive`、`bind`、`next`。运算符和操作数顺序仍须符合合同。即使交换按位或的两侧结果相同，结构检查仍会报告差异。用没有 `origin` 的旧写法可固定中间量名称。

## 故障与硬件对照

[双通道判据](../experiments/stage106/ports/README.md)为 `d22ada18`，工具冻结于 `cbf13dcd`，[逐项结果](../experiments/stage106/ports/results.json)为 `75d85f3d`。编译器基线 `b9e43c1a`，有符号候选亦复现同一份结果。下表区分编译错误、工程意图和行为首差。

| 改动 | 最先定位的位置 | 与直连预期的首差 |
| --- | --- | --- |
| 反向、漏传、重复驱动 | `pair.xum` 第 14、13、18 行分别报 `E_PORT`、`E_PORT`、`E_DUP` | 编译拒绝 |
| 异域直连绕过同步器 | `levels.xum:15:35` 报 `E_CDC` | 编译拒绝 |
| 左路中间量读取右路 | 从 `x.a.data` 追至 `pair.xum:11:31` | 第 2 拍沿后数据 1 → 6 |
| 左路就绪误接右路 | `pair.xum:17:30` | 第 2 拍沿前就绪 1 → 0 |
| 两路整组交换 | 从 `x.a.data` 追至 `pair.xum:12:32` | 第 2 拍沿前就绪 1 → 0 |
| 调换具名实参顺序 | 原合同通过 | 无 |

这三处可编译错接全部检出。交叉配置有意交换两组时，更新来源合同和独立预期后通过；反过来将交叉合同套到直连工程也被拒绝。成组检查不能证明交付次序、采样拍号或算法正确。

[逐字段顶层](../experiments/stage106/ports/flat/pair.xum)、方向接口、具名实参换序、合法交叉四版各跑 24 拍，逐拍查沿后，从第 2 拍起另查沿前。14 个外部引脚顺序、5 条实例路径及 `pair.x.bank.saved`、`pair.y.bank.saved` 各 4 位不变。每路接收后寄存一级，就绪组合返回。四个版本综合后均为 8 个触发器、0 个组合单元。[双时钟电平同步](../experiments/stage106/ports/levels.xum)另跑 14 个事件，含初始未知和同时沿，使用 3 个触发器。

五版各跑四格式综合前后，共 40 次硬件回放。逐次对照新进程与 V1 常驻编辑的首错或来源、签名、IR、映射、四种输出和轨迹，并撤回重放。可编译的通道编辑只重建 `pair`，复用子级和寄存器两个定义。这里检查增量一致性和逻辑代价，不推断器件时序或亚稳态安全。

## 独立迁移和长链反例

[岗位交接与去皮称重](stage-105-107-hold.md)独立验证的是 `origin`。前者 512 组，调换两个中间量的来源后，直接检查仍通过，新检查追到第 5 行的错误来源。第 3 组的当值人员编号应为 0、实得 1。后者两份独立首稿各通过 128 组，硬件相同，不能由单次修改判断效率。`links` 的依据是前述公开工程，两项功能均留在可选工具层。

在公开压测中，`cbf13dcd` 递归追查 600 个连续别名时耗尽了 Python 调用栈。`8ec14ffa` 改为逐层核对，保留各层直接引用与位置。[链式回归](../experiments/stage106/test_links.py)检查全部 600 层，再改动第一个绑定，错误定位到 `tmp[0]`。用[有符号候选](stage-104.md) `b2a5c61f` 复核 11 个测试、双通道与双时钟报告，以及独立迁移的三份工程和六份修改。结果与归档一致，复跑不计为新作答。

## 复测

先构建默认 release。接线检查用 Python 3.10+ 标准库，硬件对照另需 Icarus 和 Yosys。

```sh
python3 -m unittest discover -s experiments/stage106 -t .
python3 -m experiments.stage106.ports --compiler target/release/xumi
python3 -B -m experiments.iteration.shape target/release/xumi --verify
```
