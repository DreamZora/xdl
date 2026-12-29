# 独立修改任务　带变化回执的可编程输出寄存器

修改同一份 [占位模块](PatchRegister.xdl.in)，保留端口和参数。用普通参数化 XDL，W 为任意正位宽。本轮分别核验 W=8 和 W=65，不得写死样本或增加额外延迟。

- 上升沿同步高复位，优先级最高。复位后 word 全零、changed 为零。首个复位前两个寄存器均未初始化。
- 非复位时，apply=0 保持 word、清零 changed。apply=1 时，对每一位，mask=0 沿用旧 word，mask=1 改用 data。沿后的 changed 只报告这次写入是否实际改变了任意一位，和 word 同拍更新。
- 控制 clk、rst、apply 均已知。mask、data 可能部分未知，旧 word 也可能含未知位。将每个未知位视作独立地可能为 0 或 1。对于每个输出位，所有可能结果相同则保留确定位，否则输出未知。mask 的未知位遇到相同的新旧确定位，必须保留该值。changed 仅当至少一位确定改变时为 1，每位都确定未改变时为 0，其余情况为未知。保持一个未知位本身不算变化。

手写组在模块内用原生表达式和寄存器，禁止外部依赖。复用组须实例化一次 std.bits.XMaskMerge，使用它的两个结果，可在文件头 import std.bits as B。它是普通组合模块，接口如下。merged 和 changed 分别满足上面 apply=1 时的更新与变化定义，时序和使能均由调用方负责。

```xdl
module XMaskMerge[W: pos = 8](
    in prior: uint[W], in replacement: uint[W], in mask: uint[W],
    out merged: uint[W], out changed: bit
)
```

先提交首稿，再以同一编译器分别展开两档。每组可查看题面、模板、docs/syntax.md、自己的代码与编译输出。禁止查看判据、其他答案、库实现和既有示例。编译后允许一次自行修订，保留首稿、首次编译记录、最终源码和修订原因。无修改则声明沿用首稿。独立采样在交卷后统一运行，不回传私有向量。
