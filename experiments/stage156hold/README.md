# 第 156 阶段盲测：共享格式与选择性插拍

基线 `18f0c1b2`。两个匿名题分别比较原有工作流和辅助工作流。每题每臂一份，交替派发，不重做失败样本。每份仅给同一题面、起始工程和公开输入，另给该臂授权的操作说明。默认模型独立会话，不继承实施过程。原有工作流可用稳定的编译、签名、回放、差异、追踪等操作；辅助组额外获得新工具。禁止互读、接触隐藏判据或改动原件。

- [转发器](hub/task.md)：同宽传输格式变动，检查两路发送和接收、旁路保持与引脚位序。独立模型分别维护两条有效快照，不能靠整字环回验证。保留 W=1、5、9 三档。独立注入同型错接、只改一端的格式错误。
- [整形器](press/task.md)：只给指定实例增加一个有效采样级，不能改变同特化的另一处或其他位宽。独立模型按使能记采样历史；保留 W=1、4、9 三档。查不中断的停顿、冲洗优先级和同时使能。另验行为正确而状态超预算、未改分支被改动。
- 每个保留配置 257 拍，以复位开始，逐沿前后核对。另验旧快照与撤回后冷构建一致性；把新工具本身的拦截与独立评分区分开。用两种 RTL 与两级 RTLIL 综合前后回放。面积和组合级数按 Yosys `synth -flatten -noabc`。
- 15 分钟内保存首稿，之后只允许根据公开编译、公开行为或公开预算失败修改至多两次。公开通过即收卷，隐藏检查不供反馈。保存原始作答、可见输入字节、从读题到提交耗时、修订、越界变更和验证结果。只计实际可观察的工具与编辑代价，无法取得的模型版本和 token 统计标为未测。

## 冻结基线

两题均从同步高复位上升沿开始，沿前值取该拍输入与旧状态，非复位沿后取本次状态。每题三种 W 共 771 拍，刺激与预期由[独立历史模型](oracle.py)给出。只交给作答者各自的题面、全部起始 Xumi、公开六拍及同一套端点和成本要求。[转发器](hub/review.json)的三份输出集合和[整形器](press/review.json)的两份集合共享各题的输入序列；同输入上的未修改分支必须保持行为。

以下命令核对起点：[编译与判读](checks.py)分别比较磁盘冷构建、常驻替换与撤销，再用 Yosys 和 Icarus 按引脚检查四种输出。宿主需要 Python 3.10+、Yosys 0.52、Icarus 12 和 vvp；程序自身不调用 Python。历史基线使用第 143 阶段的静态 ORC 程序 `3f2e46a8`。

```sh
python3 -m experiments.stage156hold "$jit" --starting --orc
```

## 对照首稿、终稿与故障

[压机的原始题面](press/task.md)保留当时误写的 `FLAG: nat = 0`，仅用于解释两份首稿的相同失败。实际按 [press_lane 终稿](answers/press/review/3/press_lane.xdl)使用 `STAGES: pos = 1`，右路传 2，静态分支写在 `next` 前。

```sh
python3 -m experiments.stage156hold "$xumi"
python3 -m experiments.stage156hold "$jit" --orc --simulation-only
```

第一条重放[冻结答案](answers/attempts.json)、[隐藏预期](oracle.py)、[全部硬件结果](hidden.json)和[局部及全量操作](safeguards.json)。第二条另查静态程序的两种引擎，跳过外部综合。两条都在临时目录重放原始设计、未保存修改、撤回和冷构建。检查同一个工程的实际状态路径与每项输出，不能由验收工具的 `checked` 状态推断独立题通过。

要单独看转发器怎样从一条信号检查两个文件，进入此目录并使用绝对路径 `xumi`：

```sh
w=$(mktemp -d)
cd hub
set -- assist hub.xum --lib frame.xum --lib unframe.xum --lib bypass.xum \
    --review review.json --path wire_a
"$xumi" "$@" > "$w/start.json"
d=../answers/hub/review/1
set -- "$@" --baseline "$w/start.json" --replace frame.xum="$d/frame.xdl" \
    --replace unframe.xum="$d/unframe.xdl"
"$xumi" "$@"
"$xumi" "$@" --full
```

[独立判读](review.py)另外构造未覆盖标志的反例。按原合同执行全量计划也不能检测未声明的同型来源，补足独立合同后拒绝。该反例不参与修订。完整测量口径见[第 156 阶段配对报告](../../docs/stage-156-hold.md)。
