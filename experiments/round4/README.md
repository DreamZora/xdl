# 第四轮配对修改

## 预登记

只比较 F15 局部类型和 F20 边界归零弹性级。四个题包由 [material、prepare](./__init__.py) 生成。F15 原写法保留未标注 let，候选允许同一局部声明指定类型。两边都禁止定宽后缀并使用同一份隔离编译器。F20 原写法用显式方程，另一份用第二轮 Stored。两边使用同一默认编译器。每次只交付一个任务和其源码，不提供其他题包。作答前冻结模板、向量生成和判据。

每臂一个独立作答者。交错发题，顺序为 width-old、queue-lib、queue-old、width-local。读取题面起限 300 秒，先交首稿。首稿后只给第一次公开编译反馈，允许一次修复。隐藏刺激不作为修改依据。仅可改题面指定文件。比较首稿正确率、误改文件和改动行、重试次数、真实用时与可观测的 token。额外的重放只增加工具运行数。每臂 4 个不同宽度各 512 拍，检查沿前、沿后、复位、边界、同拍竞争或背压及无效期。未提交、超时与错误都保留。依据源码另审表达约束。

人工组用相同任务包、时限、反馈和独立分配规则。现有题库的作者、看过隐藏输入和看过对应答案的人不应计入新独立作答。未取得独立人工样本前不正式收录。单个样本也不足以证明普遍效率变化。

## 首稿结果

`8dc0cfa` 冻结题目与向量后，在四个新会话中分别投放一个匿名目录。每个会话只可见任务文本、顶层及适用的只读库，先写首稿，禁止自行编译。各文件与[时间记录](answers/session.json)由作答会话写入，评分在独立目录完成。四份均首次编译及隐藏验收通过，均只修改指定文件。没用到修复机会。原始起止时间从读取题面前到写完首稿，包含工具等待，不含分发及评分。未获得精确模型构建号和 token 数据。

| 首稿 | 通过拍数 | 新增 / 删除行 | 用时 |
| --- | ---: | ---: | ---: |
| [未标注](answers/width-old/Step.xdl) | 2,048 | 1 / 1 | 7.937 s |
| [局部标注](answers/width-local/Step.xdl) | 2,048 | 1 / 1 | 7.784 s |
| [显式链](answers/queue-old/Chain.xdl) | 2,048 | 8 / 3 | 11.444 s |
| [边界归零](answers/queue-lib/Chain.xdl) | 2,048 | 4 / 3 | 10.584 s |

复查首稿可见，未标注版本两处借用 count 构造零，局部类型版本直接写 131 和 7。显式链增加两份寄存和反压逻辑，库调用增加一个实例，两者都保持无效输出归零。对照和候选首稿通过率相同。每臂只有一次独立作答，时间不能用于排序，修复收益未知。真人组未收集，不能据此纳入正式语言或标准库。

## 从仓库根复测

F15 在 8c 后的源码不再直接应用，第三轮记录了[首次迁移](../round3/scaling/FREEZE.md)。从历史 Git 对象在临时目录构建原公开补丁，保留当时的源码与接口。使用 Python 3.10+、Git、tar 与 Rust。F20 使用默认 release。测试不依赖原始作答目录，向量按已冻结的参数和种子重建。

```sh
cargo build --release --locked
python3 -m experiments.round4.build
python3 -m unittest experiments.round4.test_pairs
python3 -m experiments.round4 > target/round4-replay.json
diff -u experiments/round4/results.json target/round4-replay.json
```

另可由组织者在空目录分发单独题包。向作答者只交付这一目录。首次编译后保留原稿及诊断，修复稿单独保存。执行隐藏评分时使用只读库原件，另行检查交回目录是否改动了其他文件。未按指定方法表达增量、改接口或擅改库的提交，即使通过向量也不能判通过。已看过题面及答案的人需要另出独立题。

```sh
python3 -m experiments.round4 --task queue-lib --prepare target/participant
python3 -m experiments.round4 --task queue-lib --answer target/participant/Chain.xdl
```
