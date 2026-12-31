# 同宽错接：哪一拍真的写错？

在[单槽写端口](writer.xum)中把 `next held` 的数据源从 `data` [错接为](miswired.xum)同为 8 位的 `address`。两个设计在第 14 拍都读回 13。用下面的命令同时看槽内、总线和实际写入，不需要 Python：

```sh
d=experiments/stage128/public
target/release/xumi diff "$d/writer.xum" "$d/miswired.xum" --sim "$d/writes.jsonl" \
  --state held --transaction 'wvalid&ready:waddr,wdata' --json
```

[14 拍输入](writes.jsonl)中，地址 0 只读，255 未映射，分别返回错误 1、2。上升沿前 `wvalid & ready` 且未复位才写入，`last_written` 在该沿后反映已提交值。

- 第 2 拍沿后 `held` 从 27 变成 0。只读地址不执行写入，输出此时仍相同。
- 第 3 拍沿后 `wdata` 从 169 变成 4。第 4、5 拍停顿，直到第 6 拍才真正向地址 4 写入。第 9 拍同步复位取消地址 12 的请求，即使沿前有效且就绪也不写。
- 两版各写四笔，第 6、12 拍两笔数据不同。若只观察 `last_written`，首差到第 6 拍沿后才可见。原生结构报告指向唯一改变的寄存器 `writer.held`，两版各声明 25 位；实际综合将错接后相同的两个 8 位寄存器合并。

## 插拍不等于事务正确

第二个工程使用[双轴控制器](../../stage113/synth/axis/old.xum)，只给[横轴插一级](../../stage113/synth/axis/new.xum)。纵轴、使能和两个采样实例不动。[独立历史模型](../../stage113/synth/oracle.py)给出 257 拍输入以及旧版的全部预期。第 2 拍沿后横轴 `pan_cmd` 从 37 变成 0，子实例寄存器 `horizontal.held` 仍一致。

- 用 `--delay pan_cmd=1` 比较同一复位区间内相距一个有效沿的输出，250 对一致。三个区间的末尾各有一拍不能配对。
- 用 `--transaction execute:pan_cmd,tilt_cmd` 按使能采样两轴，166 笔全都错位。数据晚一拍可以解释横轴波形，不能解释为什么使能仍在原来的拍上。

两例都只需改一个顶层文件。与逐行对照两版解释结果相比，写端口只指定一次接收条件和两个数据字段；双轴例另指定一条延迟假设。请求是否被取消、哪个引脚代表实际提交，仍由工程协议决定。有限输入一致不能证明等价。

## 从仓库根复测

实测修订 `2a88b278`，使用 `CARGO_PROFILE_DEV_DEBUG=0` 构建的 `target/debug/xumi`（dev，关闭调试符号）。下列命令可用 release 构建复跑相同判据。

```sh
cargo build --locked --release --bin xumi
python3 -m experiments.stage128.public.check target/release/xumi
```

[验收器](check.py)需要 Linux x86-64、Python 3.11+、bubblewrap、Yosys、Icarus 和 vvp。原生比较、解释、拒绝与恢复运行在清空环境并断网的隔离目录中，仅挂载 `xumi`、基础运行库和输入。捕获另挂可写目录；离线重放只挂错误包作输入。改变同路径旧版内容报 `E_STALE`，恢复旧基线后将新版改成等价重排，完整 14 拍、四笔写入一致。

写端口的每版另用 56 个显式事件复测，每拍电平依次为 0、0、1、1，正确版和同宽错接版的首笔写都发生在事件 23。临时注入三项独立编辑：交换或运算两端时结构改变但轨迹相同；将只读错误改成 2 时第 2 拍沿后检出，写事务仍相同；停顿中错误覆盖槽时第 4 拍沿后检出，第 6 拍少写一笔，未配对项不会越过复位配给第 11 拍。

宿主机按各版独立引脚预期核对 Verilog、SystemVerilog、字级和门级 RTLIL，七版共 56 条综合前后回放通过。Yosys 0.52 `synth -flatten -noabc`，Icarus/vvp 12.0；下表为触发器位数、单比特组合单元和最长组合级数，不代表布局布线时序。

| 工程 | FF 位 | 组合单元 | 级数 |
| --- | ---: | ---: | ---: |
| 写端口，正确及等价重排 | 25 | 50 | 7 |
| 写端口，同宽错接 | 17 | 42 | 7 |
| 写端口，错误码改变 | 25 | 49（门级直出 48） | 7 |
| 写端口，停顿时覆盖 | 25 | 49 | 7 |
| 双轴，原版 → 横轴插拍 | 17 → 25 | 0 | 0 |
