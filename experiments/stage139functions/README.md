# 让记录和基础字使用同一条规则

[运动控制](generic/motion.xum)在同一个上升沿决定路线和速度。`stop` 优先于 `load`，否则保持。函数 `issue[T]` 将类型转交给 `latch_when[U]`，停车时返回 `T.zero`。路线仍是 `Destination`，速度仍是补码；方向比较留在知道符号的调用方。与[分别定义的四个函数](explicit/motion.xum)相比，每次修改停车优先级只需要改一个函数。

从仓库根运行。第二拍装入 5 位补码的最小值 −16，第三拍停车同时请求装入新值，停车优先。

```sh
d=experiments/stage139functions
target/release/xumi "$d/generic/motion.xum" --sim - <<'JSON'
{"inputs":{"rst":1,"stop":0,"load":1,"request":7,"rate":1},"expect":{"position":0,"speed":0,"reverse":0}}
{"inputs":{"rst":0,"stop":0,"load":1,"request":5,"rate":16},"expect":{"position":5,"speed":16,"reverse":1}}
{"inputs":{"rst":0,"stop":1,"load":1,"request":7,"rate":1},"expect":{"position":0,"speed":0,"reverse":0}}
JSON
target/release/xumi "$d/generic/journal.xum" -P W=65 --emit sv
```

[日志去重](generic/journal.xum)只在来源和消息都与最近一次记录相同时报告重复。`flush` 使历史无效但保留原显示值；同步复位才把它们清零。带两个类别约束的 `repeated` 将两种数据分别交给同一个 `same`。调用时按名称指定类型，与声明顺序相反。对照[两个具体的相等判断](explicit/journal.xum)，状态与控制逻辑不变。

## 复跑公开对照

宿主依赖 Python 3.11+ 标准库、支持非特权用户命名空间的 Linux x86-64、bubblewrap、Yosys、Icarus Verilog 和 vvp。用户直接运行上面两条命令无需这些开发依赖。

```sh
python3 -m experiments.stage139functions target/release/xumi > target/stage139functions.json
cmp experiments/stage139functions/results.json target/stage139functions.json
```

[检查程序](__main__.py)在临时目录改默认宽度，对两种写法分别建立[隔离会话](../iteration/standalone.py)。只挂入程序、基础动态库、单份 Xumi 和激励。首次请求、热重放、两次故障编辑及各自撤回在同一个进程执行。复用计划必须命中；注错使进程退出码为 1，撤回须恢复全部产物与轨迹。用独立整数和元组模型判定输出，首拍在复位后采样，其后每拍检查沿前和沿后。

- 每种宽度遍历全部 8 种记录。小于 65 位时遍历所有字；65 位选零、1、符号分界前后三个值和全一。运动控制覆盖暂停、停车和再次装入；日志覆盖仅改来源、仅改消息、空拍、重复和清除后的重新记录。
- 把记录错接到速度或消息实参，要求 `E_TYPE` 指向错误实参，包含记录与字同为 3 位的情形。两条同类型控制线交换、两个布尔判断错误地取或都能通过类型检查，要求分别在第 2 拍 `position` 和第 4 拍 `recorded` 检出错误。
- 在宿主用同一份程序[从 CLI 重建四种输出](../stage107/__main__.py)，要求与隔离会话的对应结果逐字节一致。两种 RTL 分别以 Verilog 2005 和 SystemVerilog 2012 独立解析；两级 RTLIL 分别由 Yosys 读回。四种输出均在通用综合前后以同一预期逐项回放，并检查顶层引脚顺序、触发器位数、组合单元数和最长组合级数。

## 七档的硬件代价

候选 `09839f90` 调试构建、Yosys 0.52、Icarus 12.0 的[逐档记录](results.json)中，每种写法各检查 2,962 拍、5,917 个观察时刻。两种写法合计 112 条硬件轨迹。两种写法和四个格式在同一档的三项代价一致；表中每行只列一次。组合级数取 `synth -flatten -noabc` 后单比特网表中的最长组合链，不代表器件时序。

| 工程 | W | 拍数 | 触发器位 | 组合单元 | 组合级数 |
|---|---:|---:|---:|---:|---:|
| motion | 1 | 83 | 4 | 1 | 1 |
| motion | 3 | 323 | 6 | 1 | 1 |
| motion | 5 | 1,283 | 8 | 1 | 1 |
| motion | 65 | 243 | 68 | 1 | 1 |
| journal | 1 | 130 | 7 | 18 | 9 |
| journal | 3 | 514 | 9 | 22 | 9 |
| journal | 65 | 386 | 71 | 146 | 14 |

两套实现都在展开时拒绝了记录与字的错接，也都需要行为检查来定位同型误接。泛型的收益是减少需要同步修改的实现，不会自动理解 `stop` 和 `load` 的业务含义。
