# 第 96 阶段　可变形状与连接

基于开发版 `cedfa971` 的默认语言，不引入类型导入。公开输入、故障与判据先于实现固定。独立修改题由未参与设计者另行封存。此次比较的是既有语言、显式手写和外部生成器，均采用普通 Xumi。

| 顶层 | 参数与合同 | 独立预期与侧重点 |
| --- | --- | --- |
| sum_tree | N 个 W 位无符号数，第 0 项在最低位，输出 W+bits(N−1) 位精确和。N=1 保留一位零高位 | 用整数求和，逐项单热、全一、全零、随机。N=1、3、5、8、17 及 W=1、3、17、65、129。注错漏尾项、混淆等宽邻项 |
| crossbar | N 个 W 位输入可被 M 个端点独立选取。L=1 从低到高，L=2 从高到低。每个 K 位索引与对应输出始终第 0 项在低位。K 能编码 N−1，满编码时所有项均有效，越界输出 0 和 hit=0 | 用列表直接索引，遍历每个输出、广播、零值、越界和随机。N×M 含 1×1、4×4、5×3、3×5。复用[第 94 阶段](../stage94/README.md)的行优先布局、七位元素和三位列号。注错颠倒来源 |
| pipeline | N 个独立 W 位槽，正沿同步高复位。各槽可同拍弹出并接收，stop 位仅拒绝本级新项。flush 禁止握手，清除优先于更新。任何空槽数据为 0 | 用占用表跟踪每沿可移动的令牌并按实际握手维护独立队列。首拍复位后核对沿前、沿后、背压、排空、替换、复位取消和各级独立停顿，N=1、3、5。注错交换同宽端点、颠倒优先级 |

每题用一档手写展开和按坐标生成的外部脚本对照，按硬件结构和所需编辑数分别评价。流水另将相同更新规则写成显式表达式、纯函数和局部具名数据选择，保留唯一更新点。复测接口方向、平铺次序、各级寄存器和实例坐标、定义共享及缓存命中前后产物。失配报告首拍和引脚。沿用[第 93 阶段的接线判据](../../docs/stage-92-wiring.md)，合法重排单验。参数为正整数，非法零、超限、重复绑定或驱动、运行期下标、错方向和跨域均应拒绝。合法零次展开不得求值未执行的绑定。

解释仿真与双 RTL、两级 RTLIL 综合前后按相同激励检查。记录通用综合后组合单元、触发器和最长组合级数，区分静态展开量、生成文本与手写来源。功能验证允许并发，耗时不作排名。出现故障先固定最小输入、诊断与修复前后差异。

## 改配置

从仓库根执行。上层工程可直接用 `inst u = sum_tree[N = 3, W = 3](words = data)`，传入 `--lib experiments/stage96/sum_tree.xum`。以下三个顶层只依赖普通 Xumi，流水另传单级文件。

```sh
x=target/release/xumi
d=experiments/stage96
"$x" "$d/sum_tree.xum" -P N=3 -P W=3 --sim - <<'END'
{"inputs":{"words":511},"expect":{"total":21}}
END
"$x" "$d/crossbar.xum" -P N=3 -P M=5 -P W=17 -P L=2 -P K=2 --emit sv
"$x" "$d/pipeline.xum" --lib "$d/slot.xum" -P N=5 -P W=17 --emit v
```

- [加法树](sum_tree.xum)由最后一个非叶节点向根归约，N 非二次幂时无需补项。适合可交换的精确加法，不把有优先级的归约按同样方式重排。
- [交叉选择](crossbar.xum)是 M 个独立的 N 选 1。L 只改输入字次序，不倒转字内比特。M 个索引均从低位打包，越界请查 `hit`。输入可以被多个输出选中，不执行仲裁。
- [流水](pipeline.xum)的 [单级](slot.xum)无直通。第 i 级只在 stop[i]=0 时接收，已持有的项仍能送出。复位沿不计握手，沿后清空；flush 另在沿前屏蔽就绪和有效。空级输出 0。反向就绪随级数形成组合路径。批量接线的另一种写法见[按方向分组](grouped/pipeline.xum)及其[配套槽](grouped/slot.xum)，两文件一起使用。

## 重放

Python 3.10+ 用于独立参考和外部生成对照。短测用 `python3 -m experiments.stage96 --quick`。完整命令另需 Icarus 和 Yosys。已有[公开输入与结果](../../docs/stage-96.md)和[独立修改题](edit/README.md)，后者分开运行。

```sh
python3 -m experiments.stage96 --compiler target/release/xumi > target/stage96-full.json
diff -u docs/measurements/stage-96/results.json target/stage96-full.json
python3 -m experiments.stage96.edit --compiler target/release/xumi > target/stage96-edit.json
diff -u experiments/stage96/edit/results.json target/stage96-edit.json
python3 -m experiments.stage96.comparison --compiler target/release/xumi > target/stage96-delta.json
diff -u docs/measurements/stage-96/comparison.json target/stage96-delta.json
```

固定结果按原工具版本比较；使用其他构建时，先按诊断、事件和硬件路径查差异。首次选择器可在 `e4f5192e` 修订用 [runner.suite](runner.py) 重放，取 `crossbar_` 各项的 `designs.native` 对照[初版结果](../../docs/measurements/stage-96/one-hot.json)。
