# 62b　按有效推进次数对齐帧标签

**只需要末端输出时，优先复用一次 [std.queues.XDelay](../experiments/stdlib/std/XDelay.xum)。** 给它指定实际深度，能按深度分配状态，并保持空泡输出为零。把同一个组件逐级串接也能传递所有有效数据，但会为每级的外部保证支付组合逻辑成本。

## 工程接口

[FrameTags](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/stage62flow/packed/FrameTags.xdl) 使用 4 位帧号，给每个输入项加上当前帧号和最高位的结束标志，支持 N=1 到 4。每个上升沿先检查高有效同步复位，复位取消所有在途标记并将帧号清零。非复位沿上，若末端为空或接收端置位 consume，则 ready_in 为 1，允许整条链一起推进。消费发生在沿前 valid_out 和 consume 同时成立时。

当 valid_in 且 ready_in 时移入一项。若这一项有 last 标志，帧号在沿后加一，满 16 帧后回绕。若只有 ready_in，则移入空泡。无效输出的 tag 为零。阻塞时已提出的有效输入必须保持，帧号不能递增，输出也不能重发。第 k 个推进沿接收的项在第 k+N−1 个推进沿后可见，最早在第 k+N 个推进沿消费。这里没有逐级独立的反压。

| 源码 | 顶层有效行 | 展开状态 | 定位方式 |
| --- | ---: | ---: | --- |
| [逐级声明](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/stage62flow/explicit/FrameTags.xdl) | 28 | 28 位 | first 至 fourth，静态选择最后一级，其余寄存器仍参与更新 |
| [单个移位组件](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/stage62flow/packed/FrameTags.xdl) | 19 | 4 + 6N 位 | delay.stages 的最低 6 位是最近移入的字，最高 6 位为输出项 |
| [生成单级实例](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/stage62flow/generated/FrameTags.xdl) | 28 | 4 + 6N 位 | 每级 delay[i] 独立保存 6 位，共用一份 N=1 特化定义 |

有效行剔除空行和整行注释。后两种都显式绑定现有的 std.queues，表中未计重复使用的库代码。初次把 advance 定义在对应的 present 局部值之前，得到 E_NAME。层次版直接读取实例的 valid_out，实例声明可以稍后出现。手写版的寄存器声明必须放在局部组合值之前。

## 组合单元为什么会增加

[源码](../examples/stage62flow/) `313c86b2`、[逐项验收](../experiments/stage62flow/__main__.py) `c2d358ed` 与[归档和对照](../experiments/stage62flow/results.json) `96a1ddb1`。每项使用 Yosys 0.52 的 `synth -flatten -noabc`。在同一写法和深度下，双 RTL、字级和门级 RTLIL 导出四路的计数一致，剔除层次标记。

| N | 各写法触发器 | 手写或单个 XDelay 组合单元 | 生成 N 个 XDelay 组合单元 | 生成链只在末端屏蔽 |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 10 | 15 | 15 | 15 |
| 2 | 16 | 15 | 20 | 15 |
| 3 | 22 | 15 | 25 | 15 |
| 4 | 28 | 15 | 30 | 15 |

生成链的每个子模块都按自己的有效位把无效载荷置零，下一拍会将该值写入后级。层次展平后仍在每个寄存器边界保留 5 位选择。为验证来源，实验在临时目录建立私有副本，去掉子模块的无效置零，在顶层统一屏蔽最终出口。其余接线、停顿与状态不动，四路实际输出在综合前后与独立预期一致。每去掉一处中间屏蔽少 5 个通用单元。

此优化改变了无效时的内部数据，只适合不观察中间无效载荷的设计。原标准库的每一级若单独对外使用，仍须兑现无效数据为零的约定。没有替换库实现，也未推断其他位宽、器件映射、物理面积或频率。

## 行为和故障

[参考模型](../experiments/stage62flow/__init__.py)用推进序号标记应在何时送达，单独跟踪帧号，不复刻某一种移位实现。每个深度共 400 个上升沿、1,600 个事件，含沿前、沿后、停在高电平改变数据及复位、下降沿撤销脉冲。首次上升沿之前输出 7 位全未知。首沿复位后准备接收，输出无效且数据为零。解释器用已知位掩码检查。四路硬件综合前后都用 [Icarus 测试台](../experiments/stage62flow/bench.v)逐位核对，最终全部排空。

| N | 接收 | 交付 | 取消 | 阻塞 | 误增帧号时首差事件 |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 184 | 181 | 3 | 168 | 58 |
| 2 | 185 | 179 | 6 | 169 | 82 |
| 3 | 185 | 176 | 9 | 168 | 86 |
| 4 | 184 | 173 | 11 | 168 | 90 |

每个深度均有一次在末端阻塞时复位，另有四次帧号回绕。三种原始写法均单独删去帧号更新条件中的 advance。共 12 个错误修改，解释器对独立模型的首差见表。另核对故障版本的字级 RTLIL 综合前后保留同一个错误轨迹。

## 复测

第一条编译命令用[现行帧标签示例](../examples/stage62flow/README.md)，历史对照保留上表所列修订的三种实现。仓库根执行，使用 Icarus 12.0、Yosys 0.52 和本次 release。两次全量重建相符。更换编译器时 `--compare` 只允许程序本身的摘要变化。

```sh
cargo build --locked --release --bin xumi
target/release/xumi examples/stage62flow/FrameTags.xum \
    --library std.queues=stdlib/std/queues.xum -P N=4 --emit sv
python3 -m unittest discover -s experiments/stage62flow -t .
work=$(mktemp -d)
python3 -m experiments.stage62flow --out "$work/run" --compare
```
