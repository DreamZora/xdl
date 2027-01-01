# 第 176 阶段：首稿前区分一处调用与共享定义

公开对照使用 Xumi 0.1.0-alpha.1，源码
`2006bbf611ee7723cc9726d88fe56b2218eee9e78e02ef5fb9eb57fb9b7be6ef`。
[阶段要求](../../docs/roadmap.md#第-173-至-183-阶段)中的双实例与双探头只作公开回归。
基线能分别用 `--emit ir`、`assist --path`、`assist --review --compact`
和 `explain` 取得局部信息。候选直接从同一次审阅使用的工程图和实际草稿取数。
只改视图不能改变审阅结果。保留题按独立登记另验，不能用本目录替代。

## 预先规定的正确行为和故障

- [双通道](../stage162/panel.xum)的两个调用在第 5、6 行，均为
  `capture[MODE=1]`。只改右路为 2 时，另一路的实参、来源和复位不变。
  按[四拍独立输入](../stage162/local.jsonl)，第二拍后左、右应为 1、0。
  改共享声明则只重写一个叶文件、在父级绑定两路清空；按
  [共享预期](../stage162/shared.jsonl)第二、三拍后应为 0、1 和 1、0。
  调换同宽清空引脚须被独立接线合同拒绝。单一路径展示时也必须能查出还有另一个调用。
- [共享与分裂特化](../../examples/mapping/xumi.toml)的右路步长为 1、3，左路恒为 1。
  读取 `TraceTop.right.count` 应报告实际八位类型、上升沿、同步高复位，
  父级调用在第 8 行。切换配置不得使用旧快照，切回应恢复。对照原 `project --plan`
  的选择身份；不以报告字段的相似性判断两种令牌可互换。
- [修复见证](../stage164/fix.json)是停采时清空，另一份激励查清空与采样同拍。
  [只修部分情形](../stage164/partial.xum)仍须拒绝，非法引用不得展示上次成功的实参。
  继续核对扩展见证、重构对照和恢复。展示范围不应决定实际要重跑的测试集合。
- [双探头来源与第 34 个事件](probes/README.md)同时核对来源、动态行为和恢复。
  不允许只读生成 RTL、最终值或候选自己生成的期望。
- 小文件保留完整内容，长文件用位置补读；改变路径、展示上限或示例不改变底层快照。
  候选的示例须可用同一二进制的 `explain` 读回且独立重放。
  替换未列入输入的文件、失效基线和未知主题必须失败。只读运行不得在工程写入草稿。

## 复测

在 GitHub Actions 执行 `cargo test --locked --test assist_context --test assist_compact --test assist_cli --test review_session`。
在同一修订的两份解包程序上，令 `x`、`jit` 指向普通版和启用静态 ORC 的程序。
宿主使用 Python 3.11+、bubblewrap、ldd，隔离环境内不提供 Python、原仓库或编译工具。

```sh
python3 -B -m experiments.stage176 "$x" --jit "$jit"
python3 -B -m experiments.stage176.probes "$x" --jit "$jit"
```

收集实际读取的源码字节、补读量、提交范围、被拒绝的越区修改、选择及暂缓的测试。
这不是独立 AI 作答时间，后者以第 183 阶段预登记的配对任务为准。
