# 编译期集合：独立裁切和配对改帧

本轮验证按[共同登记](../engineering/README.md) `9985029e` 进行。2026-12-29 15:37:27 UTC 保存私有题面、原模板、独立预期与注错条件。预检时模板的 `send` 是保留字，改成 `emit_word` 后才封存。15:39:53 UTC 候选 `c3fddae3` 冻结，之后才迁移和发题。开发基线 `90e451d3`。

## 多规格裁切

[裁切要求](crop/task.md)与[独立输入](oracle.py)覆盖四种规格、单个位、尾块满与不满、组大于所选段、整字超 64/128 位、同步复位及停顿。对照[原生标量与常量函数](crop/scalar.xum)和[常量表](crop/list.xum)。参考从位串末端逐段取数，从选中的段尾部分块，不用被测偏移与取整公式求预期。原写法在基线和候选交叉核对 IR，硬件与解释均用同一候选。另查非法下标、硬件下标、非法参数和派生项覆写。错误编辑后写回原文件，核对 V1 的成功产物、诊断和轨迹与独立冷进程一致。

## 将三段链路帧改成四段

按常量表、标量顺序交错发题。每组一个新会话，分别只读[同一份要求](edit/task.md)和本组原模板（[常量表](edit/list.xdl)或[标量](edit/scalar.xdl)）。从发题目录计时，读取前记录 `start`，每份答案写入后记录 `end`，单位纳秒。不允许查阅其他资料、私下测试或请人代答。每份预算 900 秒，默认参数下编译 `--emit ir` 失败才给公开诊断，至多修订两次；通过即停。提交后对两份[原始作答](answers/)验收所有参数、位序、暂停与清零，公开结果前不反馈隐藏样本。

## 从仓库根复测

需要 Python 3.11+、Icarus Verilog、vvp 与 Yosys。把两个变量分别指向上述基线和候选的默认 release 程序。重放原始答案不会增加独立样本数。

```sh
python3 -m experiments.stage121hold "$baseline" "$candidate" > target/check-121-hold.json
diff -u experiments/stage121hold/results.json target/check-121-hold.json
```

[逐项结果](results.json)保留原始作答的计时、错误码与首差、各格式硬件规模；见[结论和边界](../../docs/stage-121-hold.md)。
