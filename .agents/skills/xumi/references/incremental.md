# 在同一进程里反复改设计

从技能根运行，`x` 指向可信的 Xumi 绝对路径。给 `--session-v1` 的每行都传完整设计和测试。用 `incremental:true` 复用已编好的未改特化，并保留一次成功撤回。更换输入仍从初态运行。

```sh
"$x" --session-v1 <<'JSONL'
{"version":1,"top":"assets/pair/counter_pair.xum","libs":["assets/pair/counter.xum"],"incremental":true,"sim":"assets/pair/smoke.jsonl"}
{"version":1,"top":"assets/pair/counter_pair.xum","libs":["assets/pair/counter.xum"],"incremental":true,"sim":"assets/pair/test.jsonl"}
JSONL
```

- 第一次是顶层和两个不同起始值的计数器特化，`edit.fragments.compiled` 共三项。第二次 `edit.plan=current`、`compiled=[]`、`linked=false`。检查第 4 拍沿后 `a=0,b=1`，最后一条 `checked=5`。
- 改未保存源码时另传 `overlays`，键为绝对源文件路径，值为完整正文。只改顶层接线时，未改的两个计数器应在 `edit.fragments.reused`。看 `edit.changes` 辨认源码、参数、布局、镜像和时钟方式的变化。独立支路复用不等于整图命中。
- 传 `events` 代替 `sim` 时需给齐时钟电平。切换模式可能重新链接；`engine:"orc"` 的整图机器码看 `edit.fragments.jit`。失败先查 `diagnostic.event` 和已成功的前缀；重复上一成功请求，再用独立预期核对修复。不要把缓存命中当作测试通过。

Rust 调用 `Build::incremental_simulation_plan` 后，可用计划的 `input_signals()` 和 `output_signals()` 按声明顺序取得边界信号。输入索引包含时钟；隐式沿激励仍须省略时钟。探针只加入对应观察计划的输出，不改变普通计划的端口。

默认缓冲回包先给结果字段再给完整轨迹，长轨迹按行分块保存在内存中。需要边执行边读取时显式设置 `stream_trace:true`，先读轨迹数组，再核对其后的成功标志和诊断；不可把已读前缀当作完整交付。
