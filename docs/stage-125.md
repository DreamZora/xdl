# 第 125 阶段：让接口检查载荷，不只检查位宽

**方向接口中的一个字段可以直接传记录、枚举、数组或调用方绑定的类型 `T`。** 接收方按布局解释数据时，保留具名类型到真正需要打包的边界。已有位串接口仍按原类型工作。

## 用同一组引脚提前发现行列互换

[顶层](../examples/sampling/typed/readout.xum)和[选择器](../examples/sampling/typed/pick.xum)分别定义数组和坐标。前向传递数据，反向返回就绪。两个模块各自声明本地类型，不共享声明文件。

```xumi
array Grid[ROWS, COLS]: sint[W]
struct Cursor { row: uint[$uint_bits(ROWS - 1)], col: uint[$uint_bits(COLS - 1)] }
interface Frame {
    out words: Grid, out cursor: Cursor, out valid: bit, in ready: bit
}
```

从仓库根运行开发版：

```sh
d=examples/sampling
target/release/xumi "$d/typed/readout.xum" --lib "$d/typed/pick.xum" \
  --lib "$d/slot.xum" --sim "$d/short.jsonl"
```

默认 2×3，每格 4 位。第 6 拍读 (0,2)，沿后 `reply_value=6`。只把叶里的 `Grid[ROWS, COLS]` 改成 `Grid[COLS, ROWS]`，数据总宽仍为 24 位。[旧写法](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/sampling/compact/pick.xdl)在叶内恢复数组，进入叶前只有位串，四种输出都能生成，第 6 拍才得到错误的零。新写法在 [`connect` 处](../examples/sampling/typed/readout.xum#L14)报 `E_TYPE`，同时给出[子模块字段声明](../examples/sampling/typed/pick.xum#L8)和不同的维度。

## 把载荷和回执按各自方向检查

- 普通数据字段可用 `bit`、`uint`、`sint`，也可用本模块的具名记录、枚举、定长数组和显式绑定的载荷形参。时钟、复位和其他方向接口不能当数据字段。域仍标在端点上。
- 两端接口的本地名字和字段声明顺序可以不同。按字段名、方向和数据类型连接。具名数据须同名同布局，包括嵌套字段顺序、符号、枚举编码及每维长度。位型相同的裸字不是具名值，显式逐字段绑定也要经过同样的类型检查。
- [命令队列](../experiments/stage125/public/queue/README.md)中，通用槽用 `out data: T` 传递不透明载荷，用 `in status: Receipt` 返回本地协议规定的回执。通用槽可以保存、转发和清空载荷，但不能按调用者的字段名、成员或坐标解读。接口本身没有引入第二个类型形参。
- 一个字段仍只占一个打包引脚。例中 `request.words` 对应 `request_words`。签名和 IR 的 `layout` 保留逻辑结构，`interface_pins` 给出端点路径与字段声明。物理名称不成为源码别名。没有自动插拍、跨域或握手策略。
- 同型通道交换来源、两端同时改变外部编码，仍可能合法。保留独立坐标和事务判据，不把类型检查当作行为等价证明。

## 收录依据

[任务登记](../experiments/stage125/README.md) `2ae125e2`，前端冻结 `a1d354ef`，合并原生目录后程序 `62a44538`。采用默认构建中的具名字段。没有启用 `named-data` 的接口构建仍只接受标量字。

| 轮次 | 结果 |
| --- | --- |
| [最小边界](../tests/interface_payloads.rs) | 正反向、显式逐脚、数组下标、混合符号、等宽嵌套错序、接口别名和错误撤回。未约束载荷不能借字段投影访问其内容 |
| [公开对照](stage-125-public.md) | 采样和命令各三档，每版 2,307 拍，四种输出综合前后共 96 条正常回放。两版引脚和硬件代价一致。反向回执模式错接从第 2 拍提前到编译期 |
| [独立工程](stage-125-hold.md) | 调拨双槽 421 拍，五类不匹配在编译期拒绝。两版均为 18 个物理引脚、38 位触发器和 40 个组合单元 |
| [配对修改](stage-125-hold.md#第四轮为报告记录扩展标签并增加告警) | 两份首稿各通过 631 拍。具名版改一个文件，位串版改两个；两版均 10 位触发器、15 个组合单元。把外部故障位换错后两版都在第 81 拍才暴露 |

硬件成本取同一套 Yosys 通用综合，不推断布线频率或任意工程的修改效率。公开与独立程序在合并版重放，结果与各自冻结记录一致。修订 `62a44538` 的默认 Rust 回归通过 606 项，启用 ORC 通过 628 项，默认版另跑 11 项专项检查。两版重叠项不相加。后续 `be9e8d3a` 在目录文本中补上逻辑类型和坐标，另有同宽换轴的回归。

## 单个程序也能查库

[原生目录](native-catalog.md)支持 `list`、`show`、`check`、`select`。从显式指定的根加载标准库清单，无需安装 Python 或生成中间文件。

```sh
target/release/xumi catalog check --std --library-root stdlib
target/release/xumi catalog show std.queues.fifo --library-root stdlib -P W=17
```

第 125 阶段的[隔离验收](../experiments/stage125/standalone.sh)在没有系统库和 Python 的环境中检查六个库、22 个公开签名、33 个来源文件，拒绝私有成员和缺根请求；再从同宽异形错误恢复并用静态程序完成四种硬件输出、九拍解释与 ORC 仿真。当前脚本按[标准库目录](native-catalog.md)检查 7 个库、40 个公开签名和 55 个来源文件。其他入口见[无 Python 清单](python-independence.md)。
