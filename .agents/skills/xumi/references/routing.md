# 对比整网和支路重布

若同一网络有很多接收脚，但只有少数支路争用导线或配置位，可在 [`implement`](implement.md) 显式选 `--solver branch`。先固定器件、引脚、工程和种子，只改线程数。以下用[具名异或器件](device-description.md)，从仓库根操作，三个输出目录都须是新目录：

```sh
d=experiments/stage184/description
for n in 1 2; do
  "$x" implement "$d/examples/demo.xum" --device-data "$d" --pins "$d/examples/pins.json" \
    --seed 7 --solver branch --threads "$n" --out "xor-branch-$n"
done
"$x" implement "$d/examples/demo.xum" --device-data "$d" --pins "$d/examples/pins.json" \
  --seed 7 --solver negotiated --out xor-whole
```

这三个镜像都应只有一个字节 `6e`。同种子的支路结果应有相同布局和镜像。一般电路的两种求解器可以选中不同合法路径。省略求解器时沿用工程原流程；`--threads` 只与显式 `--solver branch` 搭配，省略时按一个线程运行。线程数指定并发上限，每批最多同时处理八张网；批次边界和提交顺序不随线程数改变。

查看 `report.json` 的 `router`：`searched_sinks` 是实际发起的寻路次数，含初次和重试；`retained_edges` 是冲突修复中累计保留的边数，`whole_retries` 表示重开整网的次数。预算用尽表示本次搜索未找到合法解，不能据此判断器件无解。核对引脚、[共享资源](shared-routing.md)和远端开关的配置要求后重试；实际时序以 `timing_analysis` 为准。

改脚或重布后，用 [`device diff`](device-inspect.md) 查真实开关和配置差，不能只对照起终点或总延时。[EG4 换脚](../../../../docs/stage-194-eg4-pins.md)只交换 a、b，未换脚的 c 也改道且延时不变。两条路线要求同一个配置位取同值时，撤掉一条不能取消另一条的要求；相反写入不能出现在最终交付。

若要求某个开关在镜像中一定断开，在具名器件的 `--pins` 文件顶层加入 `"disabled_switches":["slow"]`。先用 `device inspect DIR --switch slow` 核对名字与配置条件。以[五输入表示例](../../../../experiments/stage188/reachable/README.md)为例，`area-1` 应从 `f0 f0 00 00 1e` 换到 `f0 f0 00 00 2e`。再加 `"fast"` 会封住两个出口；去掉该字段恢复。硬连线、默认或共享位仍导通也会失败，不能只看路由是否列出该开关。非空集合见报告顶层 `disabled_switches`。改变或撤回集合会使[常驻和检查点](physical-edits.md)中的旧解失效，换顺序不会。

复核搜索优化时用相同算法、种子、接脚与约束对照布局和镜像。对支路还要核对 `queue_pops`、`visited_edges` 及重试次数。正反向必须在同一导线的同一极性相遇；两端用到的并行开关可能不同，查 [`device inspect --wire`](device-inspect.md) 的来源和序号，不要把同一对端点当成同一个开关。

具名器件的配置区很大而活动图仍小时，若四次默认放置均失败，联合搜索会尝试找回合法布点。若找回的首个布局绕路，会在该布点重新寻路；只有开关总数减少且通过完整复查的方案才优先尝试。选择档位后仍按实际资源与时序评分。对比 `layout.json` 的各网开关和 `report.json` 的时序，跳数少不意味着时延一定更低。

若搜索失败后还有 [`candidate restrictions from declarations`](../../../../docs/stage-196-witness.md)，先查所列接脚的入边是否全部被禁用，每脚最多列四个来源，按省略数判断是否还需查完整接线。再按位址核对站点与开关是否要求相反的值。不同例子可能属于不同候选，不能据此推断全部布点不可行。

器件上有大量同型站点时，搜索会尝试从每个驱动和接收脚双向检查可达性，排除没有接法的候选。即使单条网能到达，所有网也未必能同时布通。[更改寄存器复位值](../../../../docs/stage-194-eg4-novel.md)也可能改变可用模式和放置顺序；排查时固定原引脚、种子及开关限制，一次只改一个条件。

若多个引脚都输出同一常量，源码照常写 `drive a = 0`、`drive b = 0`。两处都能从同一出口到达时可共享。若 `mapping` 含 [`-reachable-constants`](../../../../docs/stage-188-constants.md)，在 `circuit.json` 看 `truth:0` 或 `truth:1` 的实际数量，再按 `layout.json` 查各支路属于哪个物理出口。没有匹配电平、容量不足或必要选择被禁用时，复制本身不能让电路接通。
