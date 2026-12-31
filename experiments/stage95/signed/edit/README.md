# 95 补码控制：第四轮独立 AI 修改

## 冻结前登记

修改一个无状态控制模块，在不同位宽输入的补码全积之后按可编程边界决定输出。
接口固定，比较显式 `uint` 位型和保留符号的候选类型。用独立整数模型逐项检查
数值、控制标志与对外位型。覆盖一位操作数、异号、极值、等号和非整字宽度；
旧模板先按旧规则验收，再确认它确实不满足新要求。候选实现冻结后才公开题目和判据。

按[第四轮规则](../../../../docs/circuit-validation.md#四轮验证与收录条件)，
同一道题分别发给两个不继承历史的默认模型会话，先发候选，再发显式版。
两边各限 300 秒，只读本臂题包，只写一份完整源码，不自行编译、搜索或求助。
首稿隐藏验收失败，只把首条诊断或首个差异交回原会话，允许同预算再答一次。
超时和失败保留在分母。记录原稿、诊断、改动范围、用时和隐藏结果。
模型修订和 token 数不可见时记未测；工具重放不增加样本，不推断真人效率。

## 同一处声明顺序导致两份首稿失败

两臂首次均为 **0/1**。两份首稿在第 9 行第 5 列得到同一诊断：
`E_SYNTAX: expected }, got let. Move let before drive at 8:5`。
[题面](TASK.txt)要求保留 `drive raw = full` 和此前内容，虽然列出 `let`，但可编辑区域已经在
首个驱动之后，实际不能新增局部绑定。两个原会话只收到这条诊断，都在第二稿把比较和选择内联到
四条 `drive`。这个限制放大了表达式重复，不能用两份修复稿的长度估计一般工程的维护成本。

| 写法 | 首稿秒数、相对模板增/删行 | 修复秒数、相对模板增/删行 | 修复稿字节 |
| --- | --- | --- | ---: |
| 补码类型 | [6.208，+9/−4](answers/sint/first/limit_drive.xdl) | [4.766，+4/−4](answers/sint/repair/limit_drive.xdl) | 664 |
| 显式位型 | [6.630，+12/−4](answers/uint/first/limit_drive.xdl) | [9.709，+10/−4](answers/uint/repair/limit_drive.xdl) | 1,286 |

预登记 `c50f2dcf`，探针冻结 `520b783a`，题包和判据 `7d796ef2`，原始首稿 `639bdcba`，
修复稿 `3d6f4cdf`。先发补码版，再发显式版。两次均按读题前、写完后的纳秒时间戳取差，
包含工具等待，不含评分。两臂均无越界改动，隔离依靠目录与指令。模型精确修订和 token 未测。

[事后对照](control.py)只在临时副本把首稿中的 `drive raw = full` 移到 `drive command` 前；
两个副本的解释结果都符合新要求。这项修改超出了原题允许的区域，首稿仍记失败。
旧版 `728c782b` 的编译代码与 `cedfa971` 相同，能直接解释显式修复稿；它在补码模板的
第 2 行第 17 列按预期拒绝 `sint`。

## 隐藏判据与复核

[独立预期](oracle.py)先以数学整数乘法和闭区间钳位决定控制结果，最后才将端口按各自位宽取模。
A×B 取 1×1、1×2、3×1 时穷举；默认 3×2 以及 8×5、64×1、2×127 用边界笛卡尔积及每档
256 组固定种子随机数。每臂共 6,592 组：边界倒置 3,011 组，合法区间内全积恰等于边界
454 组，越下限 725 组、越上限 1,086 组。两份原模板逐档通过不限幅的旧规则，
对新规则的首差都在第 1 组。

两臂各修复一次后均为 **1/1**。[评分记录](results.json)中每个参数点都核对解释器、双 RTL、
字级和门级 RTLIL 综合前后的全部输出。另只在解释器交换两条边界接线，首组两端相等，
第 2 组均检出。显式修复稿用 20 处 `bit_at` 与比较结果异或，补码版可直接比较。
Yosys `synth -flatten -noabc` 后，补码修复稿的通用组合单元比显式修复稿少 4～27 个。
例如默认 3×2 下 Verilog、SystemVerilog、字级、门级分别为 127/127/127/84 和
135/135/135/90。差异限于这两份具体表达式；未测器件映射与时序。

首次整批回放综合网表时 `vvp` 超过 30 秒。按相同单进程预算复测，仅将 129 位配置的
512 组独立组合输入分成 8 批，每批 64 组，保留原行号和全部判据。两级 RTLIL 先由
Yosys 转为 Verilog，再用 Icarus 回放。仅覆盖二态输入。

从仓库根复核，需 Python 3.10+、Icarus 12.0、Yosys 0.52。旧程序见
[第 94 阶段准备](../../../stage94/xumi/README.md)，探针见[构建脚本](../build.sh)。
本机先 `source target/p38/env.sh`。对照两稿用同一探针；旧程序只用于额外对照。

```sh
set -e
probe=target/stage95signed/probe/target/release/xdl
base=target/stage94/xumi/target/release/xdl
edit=experiments.stage95.signed.edit
python3 -m "$edit.check" --compiler "$probe" --preflight
python3 -m "$edit.check" --compiler "$probe" >target/limit-drive.json
cmp experiments/stage95/signed/edit/results.json target/limit-drive.json
python3 -m "$edit.control" --compiler "$probe" --baseline "$base"
```

[发题工具](packet.py)按两份模板分别生成独立目录，示例：
`python3 -m experiments.stage95.signed.edit.packet sint "$new_dir"`。作答者先
`date +%s%N >start; cat TASK.txt limit_drive.xdl`，写完立即 `date +%s%N >end`。
原始题包只包含题面和一份待改源码。
