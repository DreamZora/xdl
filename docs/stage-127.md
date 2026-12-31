# 第 127 阶段：在设计中声明验证规则

要查“请求后两个**使能沿**内是否有响应”，在模块的 `sync` 块之后写入验证规则。下面的[风扇控制器](../experiments/stage127/blower.xum)允许多次过温请求共用一次启动。停机取消请求；掉电则说明检查所需的前提不再成立。

```xumi
verify rising(clk) before reset high(rst) enable(tick | !power) cancel(stop) require(power) {
    assert spinup: fan when hot within 2
    cover already_running: fan & hot
}
```

从仓库根运行，使用开发版原生程序：

```sh
d=experiments/stage127
x=target/release/xumi
"$x" "$d/blower.xum" --emit verification
"$x" "$d/blower.xum" --verify --sim "$d/blower.jsonl"
head -n 4 "$d/blower.jsonl" | "$x" "$d/blower.xum" --verify --sim -
```

[13 拍输入](../experiments/stage127/blower.jsonl)中，`spinup` 触发 6 次，4 次满足，停机和复位各取消 1 次。只送前 4 拍，结果是 `truncated`，退出码 2。第 2 拍触发，第 3 拍暂停，第 4 拍再次触发；两笔都没有过期。把 `spinning | pending` 改成 `spinning & pending`，送完整输入，首错是第 5 拍沿前 `fan=0`，原因 `deadline`，触发行号 `trigger=2`。恢复电路后通过。

## 先选采样点，再写条件

可以在一个模块末尾声明多个 `verify` 块。每块至少有一条具名规则，规则名在本模块内唯一。关键字按上下文识别，原有信号名仍可使用。时钟、沿、相位和复位策略必须显式写出。

- `rising(clk)`、`falling(clk)` 或 `both(clk)` 必须与一个硬件域对应。`before` 使用当前输入和本次提交前的状态；`after` 在各域同时提交、组合逻辑重新稳定后采样。停钟不推进历史和期限。
- `reset high(rst)` 或 `reset low(rst_n)` 必须与该域的极性和复位脚相符。异步断言即使停钟也清除历史；`async_sync` 还屏蔽释放的两个本地有效沿。`reset none` 显式保留复位期间的检查和历史，不改变硬件复位。
- 可选项依次写 `enable(条件)`、`cancel(条件)`、`require(条件)`。只读本拍值。执行优先级是 **复位 → 取消 → 使能 → 前提**。复位或取消清除历史与未决请求；未使能时冻结两者；使能时若前提不成立，报告 `assumption_failed`，中止本块未决项并清除历史。风扇例让 `!power` 也能使能检查，因此暂停时掉电同样可见。
- `assert 名: 条件` 要求条件成立；`assume 名: 条件` 单独检查环境，违反时仍执行本拍和以后各拍的断言；`cover 名: 条件` 统计命中。每条都可加 `when 触发条件`。未触发时不新增检查，但已经打开的窗口继续计时。
- `within N` 必须跟在 `when` 后，检查从触发当拍到随后第 N 个使能拍的闭区间。N 为 0～4096 的编译期自然数；不写期限即同拍检查。一次响应能满足所有仍打开的窗口。**期限满足不能证明逐笔交付、守恒或顺序**，这些需要独立的事务检查。

[门控行扫描](../experiments/stage127/line_scan.xum)需要两套时间基准。检查停顿时必须看到暂停拍；检查流水延迟时只数使能拍：

```xumi
verify rising(clk) before reset high(rst) cancel(flush) {
    assert held: stable(pixel) & stable(valid) when !past(run, 1)
}
verify rising(clk) before reset high(rst) enable(run) cancel(flush) {
    assert alignment: pixel == past(code, 2) when past(good, 2)
}
verify rising(clk) after reset high(rst) enable(run) cancel(flush) {
    assume connected: code < 31 when good
    assert capture: captured == code when good
}
```

`past(信号, N)` 取同块前 N 个有效样本的值，N 为 1～4096 的编译期自然数。`stable(信号)` 比较本次和上次有效样本。历史不足时计 `warmup`，不把缺失值补成零。未知位与历史不足分开：部分未知的字按未知处理；位逻辑中 `0 & x` 和 `1 | x` 仍能确定结果。观察窗口内一次未知响应后若直到期限都没有已知真值，判未知而非失败。

条件支持 `bit` 逻辑 `!`、`&`、`|`、`^` 和比较 `== != < <= > >=`。整数按另一侧类型检查范围，有符号比较按补码解释。可读同域输入、输出、具名内部信号及直接子实例输出，方向接口使用源码字段路径。相同具名布局可做相等、不等和稳定性检查。其他运算或字段投影先用普通 Xumi 的 `let` 命名。不同域分块采样，禁止直接跨域取值。

## 读首错与内部值

`--verify` 的激励每行只含 `{"inputs":{...}}`，不接收 `before` 或 `expect`。使用 `--sim` 时按原规则首拍复位，首拍没有沿前输出；显式时钟用 `--events`，首行给初始电平，后续每行给全部时钟和数据。未复位状态、部分未知或多钟用事件路径。默认解释器；支持 LLVM ORC 的构建可在适用的二态单钟轨迹上加 `--engine orc`。两种引擎复用同一监测器。

输出是一个 `xumi-verification-result-v1` JSON 对象。先看 `first` 的行号（从 1 起算）、`phase`、`instance`、规则名、源码区间、`values` 和 `history`。同一行有断言和假设违例时，优先指出断言。若没有违例，才列未知或截断；无上述情况时为 `null`。把 `replay` 数组中的各个对象逐行保存为 JSONL，以同一源码、参数、依赖和采样模式重跑即可复现首差。它只包含到首差为止的输入；后续故障和统计看原始完整轨迹。

`rules` 按实例分别记录 `triggered`、`checked`、`hits`、`pending`、`cancelled` 及首差。计数贯穿整条输入，不在复位时归零。`reset_cancelled` 是取消中由复位清掉的部分；`interrupted` 是前提丢失或未知控制中断的笔数。总体 `status` 按以下顺序取最高优先级，首差可能先于最严重的故障。

| 退出码 | 状态 | 如何解释 |
| --- | --- | --- |
| 1 | `failed`、`assumption_failed` | 断言失败或环境前提不满足。输入、编译或引擎错误也返回 1，诊断写标准错误 |
| 2 | `unknown`、`truncated` | 有无法判定的条件，或轨迹结束时窗口仍未关闭 |
| 0 | `untriggered`、`uncovered`、`cancelled` | 无有效触发、覆盖未命中或全部请求取消，不能记作检查通过 |
| 0 | `bounded_pass`、`covered` | 已判定的检查在给定轨迹成立，或覆盖命中；不表示形式证明 |

要连续查看内部值，在普通仿真命令中重复使用 `--probe`，路径从顶层模块开始、使用扁平信号名。不要与 `--verify` 混用：

```sh
"$x" "$d/line_scan.xum" --sim "$d/line_scan.jsonl" \
    --probe line_scan.captured --probe line_scan.aligned
```

第 4 拍 `captured` 从 5 变为 12，`aligned` 从 0 变为 5。探针作为额外的仿真输出，若提供引脚预期也须包含它们。显式时钟可配 `--known-bits` 看逐位已知掩码。找不到指定信号时报 `E_PROBE`。

## 规则与硬件的边界

普通硬件断言电路需要自己维护历史、有效位和取消优先级，还要从内部接线引出观测端口。[外部属性检查](stage-134-properties.md)可独立检查已有设计，但内部改名容易使单独维护的规则失效。这里在编译本模块时直接检查采样点和引用，只有显式 `--verify` 才执行。把 `captured` 改名，忘记同步 `capture` 的引用会在编译时定位到原行，报 `E_VERIFY`。独立引脚预期仍是检验规则本身是否写对的依据。

`--emit verification` 输出独立的 `xumi-verification-v1`。每个特化一份定义，包含实例和控制连接；每块的 `signals` 标明源名、物理名、位宽、符号、布局和历史深度，`expressions` 用本块从 0 起算的索引连接读数、常量和逻辑，`rules` 引用触发与判定表达式。参数及常量位型以十进制字符串表示。同一特化多次例化时，硬件、验证历史和未决项按实例独立。监测状态只占宿主内存；运行时展开上限为 1,048,576 条记录，报告重放前缀还要保存轨迹输入。

## 复测与采用依据

实现冻结在 `e68c114e`，共同开发基线为 `d45a5c3b`。从仓库根复测：

```sh
cargo test --locked --test verification --test sim_expansion --test multiclock_hierarchy
cargo build --locked --release
python3 -m experiments.stage127 target/release/xumi
```

[最小正反例](../tests/verification.rs)包括负值、错误沿、越界、同特化双实例、失败编辑后恢复、同时沿、停钟和未知控制。可选 LLVM 环境下在测试命令后加 `--features llvm-orc`；已用该构建核对解释器与 ORC 的首差、内部值和整份规则结果。大规模字面量资源保护用例按原设置忽略。

[两个公开工程](../experiments/stage127/README.md)在隔离程序上执行，宿主用独立模型、Yosys 0.52 与 Icarus Verilog 12.0 对照。行扫描 5,777 拍、风扇 1,805 拍；加入规则前后硬件 IR、双 RTL 和两级 RTLIL 字节相同，综合前后逐拍一致。移位和停顿错误分别在第 5、7 拍检出。行扫描综合为 12 个触发器、11 个组合单元，风扇为 2 和 9；未做器件时序签核。无 Python 隔离还核对了双探针、缺失路径及修复、未知掩码和反例重放。

[保留工程和独立修改](stage-127-hold.md)使用同一冻结实现。预约检查核对 10 组 59 拍和未复位的两次事件；配对修改的两份首稿都通过 19 组 141 拍。采用通用的采样、历史和期限检查；具体请求如何配对、是否允许合并响应仍由工程确定。
