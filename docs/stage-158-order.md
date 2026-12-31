# 第 158 阶段：就近书写独立方程

已有一路输出需要保持原样，另一条输出要先引入新值。可以在第一条输出之后写 `let`，再继续写下一条输出。在同步块里，`next` 也能与这些语句交错。可直接重放[寄存器交换](../experiments/stage158order/swap.xum)：

```xumi
module swap(in clk: clock, in rst: bit, out x: bit, out y: bit) {
    sync rising(clk) reset high(rst) {
        reg a: bit = 0
        reg b: bit = 1
        next a = b
        drive x = a
        let prior = a
        drive y = b
        next b = prior
    }
}
```

```sh
d=experiments/stage158order
target/release/xumi "$d/swap.xum" --sim "$d/swap.jsonl"
```

复位后 `(x, y) = (0, 1)`。第二个上升沿两条更新分别读取旧的 `b` 和旧的 `a`，同时提交后为 `(1, 0)`；再过一拍又回到 `(0, 1)`。如果把第一条更新改为 `next a = prior`，该处还没有定义 `prior`，在第 5 行第 18 列报 `E_NAME`。把最后一条更新改成第二个 `next a` 则报 `E_DUP`。

## 哪些位置可以改

- 组合模块与 `sync` 中，`let`、`inst` 和静态 `if`、`for` 可以出现在 `drive` 之间或之后。同步块还能混排 `next` 和 `drive`。先定义局部值再读取它；[子实例输出](syntax.md#rust-跨实例接线)仍可前向引用，实际组合环仍拒绝。
- 静态分支可以导出选中分支的局部绑定；不展开的分支没有定义可供外部引用。生成体内不写 `next` 或 `drive`。需要按参数选数据时，在两个静态分支中分别定义同一个名字，再在外层写一次输出或更新。
- 寄存器仍在块首声明，存储、同步器、读写端口、通道端点和直接 `connect` 仍遵守原分段顺序。`latch` 内的 `follow` 不变。局部值所在的时钟域不随方程位置改变。

[解析器](../src/syntax/parser.rs)在有后续局部声明时插入 `Binding::Equations`，记录当前 `next` 和 `drives` 各自的结束下标。读取 Rust 语法树时，两个方程数组仍含完整方程；遍历所有绑定种类的代码须识别这个边界。[展开](../src/elab/generate.rs)保留它，[检查器](../src/elab.rs)在遇到下一段局部声明之前检查先前的方程。即使前面是零次循环，也不能把后面的绑定提前给前面的语句用。

## 公开验收与历史问题

基线 `4a0af7b5` 在交换电路第 7 行拒绝 `let`。在 `eac68e65` 固定公开判据，`1f646f1b` 冻结语句顺序候选。两抽头滤波器可先写好上一拍采样与直出，再例化计算单元；组合调度器可在有效标志之后生成优先选择网络。两者都省去移动原输出，不省寄存器或逻辑。

[两项公开工程](../experiments/stage158order/public/README.md)各有三档参数。每种写法的 1,863 组输入均通过隔离环境下的解释器与 ORC，双 RTL 和两级 RTLIL 综合前后共核对 96 条轨迹。对同一后端，分组和交错写法的触发器、组合单元数和最长路径级数一致。W=4 的滤波器把上拍采样错接为当前输入，第 2 拍加权值从 45 变为 60；撤回后恢复原值和硬件产物。两种 RTL 的行列信息仍指向实际的声明和驱动行。

[压机十二份原答](ai-edit-efficiency.md#首稿为什么失败)不用改源码。在只放宽语句顺序的构建中，原来通过的四份全保留，另有第 3、5 份通过，合计 6/12。第 10 份现在能解析 `next` 后的静态分支，但仍在第 9 行拒绝分支内的 `drive`。另有两份误用 `generate if`，三份要求该构建尚不支持的 `nat` 模块参数。[逐稿重放](../experiments/stage158order/README.md#复查原封不动的首稿)不增加独立作答样本，也不替代[第三、四轮](stage-158-hold.md)。

合并[类型化参数](stage-158-params.md)后，`e5c589e8` 的静态 ORC 解包程序按相同预期[重放原答](../experiments/through165/drafts.jsonl)，第 2、7、11 份也通过，共 9/12。剩下的两份 `generate if` 和一份分支内 `drive` 仍报 `E_SYNTAX`。
