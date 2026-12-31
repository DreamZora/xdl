# 第 172 阶段：集成一个新工程，再看四语改稿

- [双探头采集与分组校验](system/README.md)从两套配置重建原版、扩展、等宽错接、修复、等价接线重构与独立 SV 接收端。用[联合复测](../through172/README.md)比对两个仿真引擎和实际 RTL；[物理台架](../through172/physical/README.md)另验布局、布线和位流。
- [四语言的九道独立修改](suite/)和[原始作答](answers/)按[预登记](../through172/README.md#独立工程与配对修改)封存。题库固定在 `47c7b306`，收卷为 `83854318`。所用 XDL 是 `4ead3aeb` 的普通 release 构建；[实测报告](../../docs/hdl-comparison-alpha-172.md)列出全提交和四语版本。试题中的 `Trial` 使用共同约定的外部模块名。

## 复算与重放

宿主按[四语台架](../paired_hdl/README.md)准备离线前端、Linux bubblewrap、Python、Icarus、vvp 和 Yosys。复算不调用编译器。复算保留 `xdl` 列名和全部原始计数。完整还原历史测试请检出 `7eaade15` 并使用报告指定的程序。以下从固定修订取出作答；使用当前 `xumi` 重放时，`x` 指向新的解包程序，起点仅变更文件扩展名，结果不计作新一轮横向比较。

```sh
d=experiments/stage172
out=$(mktemp -d)
git archive 7eaade1561958400400f575d9ec6ba538c078b1ab2cece05d7929679ddc88bf1:"$d" answers | tar xf - -C "$out"
python3 -B -m experiments.paired_hdl.report "$out/answers"
cmp "$out/answers/samples.csv" "$d/answers/samples.csv"
cmp "$out/answers/summary.json" "$d/answers/summary.json"
python3 -B -m experiments.paired_hdl replay "$x" "$d/suite" "$out/answers" -j 4
```

每个编号按稿号保存整个文件。公开与独立验收在不同目录检查同一稿；公开通过即停止尝试。重放核对端口、状态、组合资源和行为，不能补记会话时间。修改工具或题库后，另建记录，不覆盖原始结果。

## 收卷后复查诊断与修复

原始 `answers/029`、`068`、`074` 是同一题的三次尝试。用 `bb43ba19` 的普通和静态 ORC 程序分别复查八份编译失败的草稿，保留第一处错误码、位置和区间。对每份原首稿另开一个不继承对话的会话，只给原题、原首稿和新程序的公开诊断，最多再交两次。沿用原题的可改区域、公开和隐藏输入，不给其他作答或技能。补测编号下的稿号从**修正** 1 开始。

```sh
python3 -B -m experiments.stage172.diagnostics "$x" --jit "$jit"
```

[补测回执](repairs/received.json)的四份稿件由原来的独立测试台复核。先用编译器复现旧稿的拒绝，再用台架的同一组公开和隐藏输入检查修正稿及网表。可与[记录](repairs/replay.json)核对。这是同题的补充复查，不能作为新的横向作答计分。
