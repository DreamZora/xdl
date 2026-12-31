# 压缩每口的在途来源

交换机三源 A/B/C（位 0/1/2）单播到三个独立出口。当前每个出口为待交付字保留一位 full、三位独热来源、W 位数据。请在不改变任何顶层逐拍行为的前提下，每个出口省下一位状态。只改 endpoint.xum 和 outbox.xum，保持实例名、层次以及 endpoint 所有端口和参数。

outbox 保留 W、clk/rst/pop/push/ready。将 sender 和 data 合为输入 offer: uint[W + 2]，将 who 和 word 换为输出 live: bit 及 parcel: uint[W + 2]。内部只保留一位满标记和一个 W+2 位寄存器，名称自定。push 采入整个 offer；full 且停顿时保持，弹出同时 push 时以新字替换；同步高复位沿清零。live 表示非空，parcel 非空输出保存的字，空时为零。由 endpoint 对独热来源和数据一起编码、解码，具体两位来源编码自定。空时外部 who 和 word 均为零，反压、仲裁、交付记账和延迟不变。默认总状态从 57 降为 54 位，适用任意正整数 W 和 CW。
