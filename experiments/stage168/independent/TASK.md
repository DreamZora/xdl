# 一个线路包可跨多个发送段

只修改所给写法的 `encoder.xum` 顶层。每个来源依次送四位数据，最低四位来自 0 号源，最低位先编码。NRZI 遇 0 翻转电平，遇 1 保持；包首电平为 0。每次接受后保留最后一个电平作为 `phase`，包尾接受后才恢复低电平。

原版每个段尾都是包尾。现在只有**选中来源**的 `tails` 为 1 且同路 `more` 为 0 才是包尾。别的来源不能影响它：

- `more` 为 1 的段尾是普通数据，仍输出编码和 `flagged`，不报 `ending`；只要 `ready=1` 就可接受，不等 `permit`。接受后保留线路相位和来源，跨段空拍仍不换源。
- 真正的包尾才报 `ending`，须同时有 `ready` 和 `permit` 才可接受；接受后轮到下一路。以沿前 `accepted` 为准，受阻输入保持全部信号。同步高复位时调用方同时令 `online=0`，复位取消未完包。
- 保持参数、端口、状态位数、直通延迟和原有分工。手写组直接控制来源与轮转；组件组仍用 `packet.group_arbiter` 选源、传数据和回传接收，逐路结束条件送入 `last`，用 `final_item` 决定是否等结束许可、报尾和重置相位。不得旁路或修改组件。

从仓库根运行公开检查，换成自己的交稿路径。手写组省去 `--library-root` 及其参数：

```sh
d=experiments/stage168/independent
target/release/xumi "$d/answers/library/1/encoder.xdl" --library-root experiments/stage168/lib --sim "$d/public.jsonl"
```

公开样例为默认 2 路，仍须支持 5 路。每组 15 分钟，保留首稿，若公开检查失败最多再交两版，各版独立保存。
