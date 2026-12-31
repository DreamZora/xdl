# 可变采样延迟和差分参考轨

[第三、四轮登记](../../through165/README.md)。控制时序为上升沿、同步高复位。复位或清空高于采样使能，清除两路全部历史。主轨延时 N 个有效沿，N=0 直通，包括停采与清空期间；N>0 时当前沿后显示最近第 N 个有效样本。开启差分时，编码输出为该值与再早一份已接受样本按位异或；缺少的历史按零处理。对照[显式正整数编码](explicit/scope.xum)与[候选写法](typed/scope.xum)，保持主轨和单拍参考轨的身份，用第二份独立输入避免寄存器被合并。

[独立预期](oracle.py)直接索引历史输入，不逐级模拟。每轮用七档参数检查 W=1、5、65，N=0、1、2、3 与开关真、假；沿前与沿后分别打分，含停采一拍清空、复位和双路并发。核对每个展开寄存器的路径和宽度。错把布尔参数当整数、以 1 表示真、取零位宽、混用两路差分模式或撤回参数后沿用旧结构均须检出。实际语法以冻结程序为准。

[独立修改](TASK.md)在原工程上改变参考轨。每种起点一份新会话，三份源码、同一说明与两组公开激励，限 15 分钟，最多两次公开修正。每次保存完整稿、用时和首诊断。实际使用三个新增参数，零偏移、开关翻转与异宽逐项检验；未满足参数约定或新增隐性状态视为失败。两份参考解封存在 solution，不提供给作答者。

从仓库根预检显式版公开样例，x 指向 `4a0af7b5` 的程序：

```sh
d=experiments/stage158hold/params
"$x" "$d/solution/explicit/scope.xum" --lib "$d/explicit/trail.xum" --lib "$d/tap.xum" --sim "$d/public0.jsonl"
"$x" "$d/solution/explicit/scope.xum" --lib "$d/explicit/trail.xum" --lib "$d/tap.xum" -P LAG_CODE=4 -P REF_W=7 -P OFFSET_CODE=3 -P REF_TYPE=2 --sim "$d/public1.jsonl"
```

## 核对实际行为与状态

在仓库根运行，下列两条只验证显式版。分别传入上述普通程序和静态 ORC 程序。宿主用 Python 3.10+ 整理激励与评分，需 Linux、bubblewrap、ldd、readelf。完整检查另用 Yosys 0.52、Icarus 12 和 vvp；两种 RTL 接入测试台前按各自语言模式单独解析。V1 只挂载指定程序、必要的系统库和当前只读工程，不挂 Python 或仓库。

```sh
python3 -B -m experiments.stage158hold.params "$x" --baseline
python3 -B -m experiments.stage158hold.params "$jit" --baseline --engine orc --simulation-only
```

[旧程序记录](baseline.json)包含七档原工程和八档参考解。每档 193 拍，385 个观察时刻。两种引擎各核对 2,895 拍，均按独立预期逐个输出比较。四种硬件输出在综合前后共 120 次完整回放；默认参考解确实消去所有寄存器。错把参考轨设为差分模式，第 3 拍沿后应为 6、实际 2；把参考轨清空接零，第 11 拍停采时应为 0、实际 19。旧程序拒绝候选首行的 `N: nat`。

## 冻结程序与独立作答

用 `f3853e8d` 的普通和动态 ORC 调试程序核对。两份参考解通过所有独立预期及两份公开激励，未改工程的参考轨在首拍沿后期望 13、实际 0。先派显式组，再派参数组。每份独立作答只读题面、三个 XDL 和两个公开输入，从首次读取前计时；保存后执行默认配置和偏移校准两条命令，公开通过即收卷。[作答记录](answers/attempts.json)的时间单位为纳秒。两组未报告补读，均提交一份首稿；工具输出各为 2,106 B。

从仓库根验证[参数组首稿](answers/typed/draft1.xdl)。工程清单使用字节完全相同的[参考解](solution/typed/scope.xum)，避免改写旧后缀的首稿；复验器要求二者始终相符。两档均应通过 10 拍。命名配置 `bypass`、`corrected` 对应同一组输入，逻辑状态分别为 0、57 位。接入当前开发版时 `x` 为普通程序，`jit` 为启用 ORC 的程序。

```sh
d=experiments/stage158hold/params
"$x" "$d/answers/typed/draft1.xdl" --lib "$d/typed/trail.xum" --lib "$d/tap.xum" --sim "$d/public0.jsonl"
"$x" "$d/answers/typed/draft1.xdl" --lib "$d/typed/trail.xum" --lib "$d/tap.xum" -P N=3 -P REF_W=7 -P OFFSET=2 -P REF_DELTA=true --sim "$d/public1.jsonl"
"$x" project "$d/xumi.toml" --matrix
python3 -B -m experiments.stage158hold.params "$x"
python3 -B -m experiments.stage158hold.params "$jit" --engine orc --simulation-only
```

后两条复验七档原工程和八档首稿（含两个公开前缀），另测改 W 时 REF_W 的默认值、非法开关、暂存修改和撤回。按 JSON 实际类型区分 `false` 与 0；在声明了 `nat` 和 `bool` 的版本核对 `parameter_types`。[两份首稿与原工程的结果](candidate.json)按同一配置合列硬件成本；各项与[显式基线](baseline.json)相等。外部硬件回放核对引脚和值，不用综合估算代替实际时序。
