# 使用 XDL 定义和导入库

## 验收前约定

基线 `986f401`。原有 `--lib` 把每个模块都放进全局名字表。新入口把接口清单写进 XDL，模块按名字空间隔离。测量目标是完整依赖、可定位的错误和同一实现的硬件行为。保留一个文件一个模块，参数、状态、时钟及握手沿用现有定义。库作者无需编译器插件、预处理器、Python 或 Scala。

```xdl
// blocks.xdl
library Blocks {
    export Buffer from "Buffer.xdl"
    private Cell from "detail/Cell.xdl"
}
```

```xdl
// Top.xdl
import Blocks from "lib/blocks.xdl"
module Top(in clk: clock, in rst: bit, in d: bit, out q: bit) {
    sync rising(clk) reset high(rst) {
        inst b = Blocks.Buffer(clk=clk, rst=rst, d=d)
        drive q = b.q
    }
}
```

先检查纯内存和磁盘两条入口。两库同名模块、参数化、私有依赖、菱形共享、未保存编辑、依赖失效、切回、来源映射和故障包重放必须一致。缺件、重名、路径错误、未导入、越权和成环必须定位并拒绝。变化不能影响既有无导入工程。跨用途比较组合和有状态电路，核对四种输出综合前后的行为。公开用例不计作第四轮独立语言评审。
