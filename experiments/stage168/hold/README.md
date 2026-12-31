# 共用一个命令匹配器

[手写版](plain/scanner.xum)和[组件版](library/scanner.xum)共用两位匹配历史。输入 `chars` 低八位属于终端 0。受阻终端保持字节、末项与标记；各次交付间可以出现空拍。调用方在同步高复位时同时撤下 `online`。沿前看 `accepted`，沿后看 `history`。关键字 `ABA` 必须出现在同一条命令内。

从仓库根用默认构建的 `xumi` 运行[撤销题](TASK.md)的组件首稿：

```sh
d=experiments/stage168/hold
"$xumi" "$d/answers/library/1/scanner.xdl" --library-root experiments/stage168/lib --sim "$d/public.jsonl"
```

预期检查 11 拍。把源码换成 `"$d/library/scanner.xum"`，第 4 拍沿后 `grant` 应为 2、实际为 1。单独复查题面、起点、参考改法和可编译错稿：

```sh
python3 -B -m experiments.stage168.hold.preflight "$xumi"
```

完整复测使用同修订的默认与静态 ORC 两个解包程序，分别设为 `xumi`、`jit`。宿主需要 Linux x86-64、Python 3.10+、bubblewrap、Yosys、Icarus Verilog 与 vvp。

```sh
python3 -B -m experiments.stage168.hold "$xumi" "$jit"
```

[复测程序](__main__.py)先复查题面，再将设计、显式库根和[独立向量](oracle.py)置于隔离目录。两种引擎都须按指定方式运行，组件组撤回库根必须返回 `E_IMPORT`，恢复后完整重放。宿主分开解析 V、SV，另读字级与门级 RTLIL，分别重放综合前后行为。输出[八行 JSON](results.jsonl)，每行对应一轮、一种写法和一个路数。三路组件行记录覆盖层故障的首差，格式为拍号（从 1 起）、相位、端口、应有值和实际值。判据见[预登记](plan.md)，结论见[验收记录](../../../docs/stage-168-hold.md)。
