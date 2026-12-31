# 第 91 阶段　多文件组合、层次和接口

[1.0.1 的两份程序](stage-91.md)都能用两个显式库根搭起带状态的三层电路。可直接复用的单位是参数化模块。跨文件传递记录时两端仍要声明类型，方向接口仍要按字段接线。两项成本各有不同的失败方式。改错记录布局会得到两端位置，同宽控制线接错要靠接线审查或行为对照才能发现。

每份程序各有 5 项正确接受、1 项同宽错接接受、17 项预期拒绝。每次拒绝后撤销修改，17 次恢复的来源图、签名、网表映射和仿真轨迹都与初始工程相同。另测一次命令行参数限制。两份程序逐项一致。[探针提交](../experiments/stage91/composition/)为 `ab04cc40`，见[逐项记录](../experiments/stage91/composition/results.json)。

## 可组合的电路

[Top](../experiments/stage91/composition/fixture/Top.xum) 用 `import demo.pipe as P` 引入 [Stage](../experiments/stage91/composition/fixture/blocks/demo/Stage.xum)，后者用 `import parts.regbank as R` 引入 [Register](../experiments/stage91/composition/fixture/storage/parts/Register.xum)。来源图核对两个索引、三个模块的文件摘要和归属。库根传 `blocks` 和 `storage`，颠倒顺序后产物逐项相等。没有显式指定的另一份同名库不参与构建。

- 上升沿同步高复位。每级把 `valid` 和 W 位数据组成一个 `Word` 保存。数据向后传，`ready` 从末端组合回传。每次允许推进时整链同时采样旧值，即使无效数据位也移入。暂停期间全链保持，复位优先。这里使用统一使能，每级没有独立排空策略。
- 静态循环生成 N 个实例，首末项用静态分支，N=1 时不会访问越界邻居。旁路复用同一个模块的 W+1 位特化，保存当前 `valid` 与数据的拼接值。三个参数点 (N,W) 为 (1,1)、(3,3)、(4,33)，网表映射含顶层在内分别有 5、9、11 条路径，均只有 5 个定义。共享定义的各级仍应呈现逐级延迟。
- 每项接受输入有 15 个样本。用独立队列对照沿前和沿后四个输出，首个复位沿前返回空，不推断上电值。33 位用例还覆盖第 7 个样本镜像 34 位全一、第 9 个样本暂停期间复位。修改子模块接口类型名 `Link` 为 `Local` 后，逐字段接线仍成立，轨迹相同。签名和映射核对实际方向、扁平端口与源码端点。

**可编译的故障。** 只把 Top 第 17 行的镜像输入 `b.ready=dst.ready` 改成 `b.ready=src.valid`。两者都是 bit，映射的 `references` 如实变更。第 3 个样本末端暂停，输入有效，新数据为 2。镜像应保持 13，实际变成 10，主链输出和 `src_ready` 均与正确电路相同。该项核对了错误电路的实际行为，不能计为设计正确。仅靠类型名或位宽无法判断此处的使能意图。

## 17 项拒绝和可用替代

每行按单独编辑计数。[变更表](../experiments/stage91/composition/__init__.py)和归档保留源词、文件、行列、实例与消息。表内位置用文件名及行号简写。

| 项数 | 一次改变什么 | 诊断与定位 | 当前写法 |
| --- | --- | --- | --- |
| 3 | 省略传递根、加入同键副本、把 Register 改成私有 | Stage 第 1 行 `E_IMPORT`、`E_LIBRARY`，第 6 行 `E_VISIBILITY` | 构建方传入唯一根或精确绑定，库明确导出模块 |
| 3 | 删除 Stage 的 Word、把局部类型注解改为 `R.Word`、直接调用另一个模块内的 `choose` | Stage 第 8 行两次 `E_SYNTAX` 和一次 `E_CALL` | 当前库索引导出模块。类型在模块内声明，组合逻辑可封装为普通模块 |
| 2 | 只改 Register 的记录字段次序或类型名，保持总宽 | `E_TYPE` 主位置 Stage 第 7 行第 15 列，次位置 Register 第 1 行第 68 列。改序报告 `Word field 1 (data vs valid)` | 两端保持同名同布局。改用位串会丢失此处的身份检查 |
| 4 | 接口字段改为记录、直接绑定整组 `a=src`、给输出 `a.ready` 传入值、把实参名写成 `a_valid` | Stage 第 4 行 `E_INTERFACE`，Top 第 14 行三次 `E_PORT` | 接口内使用 bit 或 uint，实例按 `a.valid` 等源码字段传入，只绑定实际输入 |
| 3 | 主链子实例增宽 1 位、反向路径接回本级、正整数 N 传 0 | Top 第 14 行 `E_TYPE`、第 13 行 `E_COMB_LOOP`、第 2 行 `E_PARAM` | 显式传宽。环报告经过 `back$gen$0` 和子模块输入输出，合法的相邻级反向接线可通过 |
| 2 | 循环内声明 `reg`、把 `struct` 移到接口声明之后 | Top 第 8 行、Stage 第 4 行均为 `E_SYNTAX` | 生成有状态子实例，数据声明置于接口之前 |

以上与[模块作用域和方向接口](syntax.md#rust-具名数据与参数化结构)一致。诊断仍有改进空间。删除本模块的 Word 后只提示期望 bit 或 uint，调换声明顺序时只提示期望右花括号。首错位置准确，消息没有说明类型可见性或声明顺序。

## 后续取舍与证据边界

- [F25](language-feedback.md#f25-自定义源码库) 和 [F26](language-feedback.md#f26-逻辑导入与库身份) 的路径、所有者和私有性在本例成立。命令行 `--emit source-graph` 只读源码头，带 `-P` 会退出 1。V1 可在同一个含参数的请求里同时生成来源图、签名和网表映射，图与单独去掉参数的命令行输出一致。这个差异属于驱动接口。未测编辑器或包管理器。
- [F35](language-feedback.md#f35-原生数据身份与组合复用) 可先改进未知类型与错序提示。若评估共享声明，应比较手写两份、由同一输入生成普通 Xumi、库导出单一声明三种方案，验证同名异构、参数特化、公开身份、失效范围和出错位置。此次只实测第一种。
- [F36](language-feedback.md#f36-原生静态生成与方向接口) 已能表达该拓扑。建议先用引脚映射核对预期端点，并以暂停、复位和实际交付验证协议。整组连接能否减少漏接或同宽错接还需独立工程验证，不能根据这一次错误引入协议特例。

本次核对解释器和映射，未独立仿真网表、测量综合代价或验证物理时序。两份构建共用实现，独立行为判据来自 Python 队列。没有把相同输入在两份构建、会话、恢复和单独命令下的回放累加为独立工程数。

## 从仓库根复测

使用 Python 3.10+ 标准库。默认路径见[运行入口](../experiments/stage91/composition/__main__.py)，可用 `--published`、`--default` 指向相同摘要的程序。入口会先核对[发行包](../experiments/patch_release/build.json)和[普通构建](../experiments/patch_matrix/results.json)中的程序摘要及版本。修改均在临时目录进行。每份程序启一个 V1 会话，每个请求再用新进程对照。含拒绝的会话预期退出 1，检查程序完成比对后退出 0。

```sh
python3 -m experiments.stage91.composition
python3 -m unittest experiments.stage91.composition.test_composition
```

第一条默认比对归档。要另存本轮结果，可加 `--save target/composition.json`，目标文件必须不存在。第二条只离线复核程序与样例摘要记录、轨迹判据和首错位置。
