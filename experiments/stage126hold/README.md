# 第 126 阶段保留工程：双台授时和充电站

在仓库根用单个 `xumi` 试[双台授时](observatory/typed/observatory.xum)。保留工程绑定[冻结的试用根](../stage126/lib/trial/stream.xum)，便于重放原答案：

```sh
xumi=target/release/xumi
d=experiments/stage126hold
s=$d/observatory/typed
"$xumi" "$s/observatory.xum" --lib "$s/timestamp.xum" \
  --library-root experiments/stage126/lib --sim "$d/short.jsonl"
```

第 2 拍收下两台的测量值和时标。第 6 拍沿后，两端显示第一份记录 `1445297`（时标 176、测量值 3505）。归档端在第 7 拍取走，监示端继续显示，到第 12 拍确认。沿后两端都显示第二份记录 `3184031`。第 20 拍同步复位，未交付项取消。

改用[位串对照](observatory/bits/observatory.xum)，沿用相同的激励，切换源码和库。宽度未列入覆盖声明的三个组件会给出提示：

```sh
"$xumi" "$d/observatory/bits/observatory.xum" --library-root stdlib \
  --lib experiments/stage116/pipeline.xum --lib experiments/stage96/slot.xum \
  --sim "$d/short.jsonl"
```

## 独立验收

[任务登记](../through136/README.md) `8f665307`。场景、随机种子、时序、反例与修改题[判据](spec.md)于 2026-12-29 16:47:49 UTC 在独立工作区封存。组件合同事先可见，冻结 `66c753b0`（16:49:00 UTC）后才读取实现、迁移并编写[整数参考](oracle.py)。默认程序基线 `d45a5c3b`。

[充电站修改题](edit/TASK.md)先发位串版，再发具名版。两次独立作答均用默认模型设置，只可读同一份任务和本臂起始源码。每份限 15 分钟，允许根据公开的 `--emit ir` 编译错误修正两次，编译成功即收卷。两份首稿均通过编译，未收到修正反馈。计时从发题前到作答文件写完，含派发开销，见[时间记录](timing.json)。模型精确修订与 token 未测。公开后重放不算新作答。

完整验收在开发机用 Python 3.11+、Yosys（本次 0.52）、Icarus 与 vvp（本次 12.0）执行。编译、仿真和导出直接调用原生程序；宿主提供独立输入与预期，复用[综合回放](../constant_math/hold/hardware.py)。

```sh
python3 -B -m experiments.stage126hold "$xumi" > target/hold126.json
cmp "$d/results.json" target/hold126.json
```

另用 Linux x86-64、bubblewrap 和[静态 ORC 程序](../../docs/stage-7d3.md#静态单文件构建)核对无 Python 的实际运行：

```sh
jit=target/static-orc/x86_64-unknown-linux-gnu/release/xumi
python3 -B -m experiments.stage126hold.standalone "$jit"
```

隔离环境只挂入程序、显式源码依赖和测试输入。[第 141 阶段](../../docs/stage-141-ram.md)起六项都要求双引擎逐拍通过，包括原位串授时版的 `observatory.line.storage`。第 126 阶段旧修订的 ORC 在此处报 `E_TARGET`。[验收报告](../../docs/stage-126-hold.md)列出首差、修改与硬件取舍。
