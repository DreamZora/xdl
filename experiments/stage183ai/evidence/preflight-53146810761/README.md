# 独立作答前的验收

正式作答使用的程序由[预检](https://github.com/DreamZora/xumi/actions/runs/53146810761)构建。冻结的编译器、库、扩展与技能修订为 `42a2ac085921f420c093131fe9a2d1ed28c28b8432644d043f0ba2df95102063`。合入封存题及判据后的实际构建是 `6a377abd04dac4ad99e9978bf84d0d518d2deef924a1a67ec3945939b0023490`。两组使用同一份 `2006bbf6` 的精简技能，区别见[配对协议](../../README.md)。

- [普通程序](preflight.json.gz)与[静态 ORC 程序](ai183-orc.json.gz)各自核对 12 项起点、参考解和可编译的反例。每题的反例均通过公开检查，在独立输入上由原生执行与四种硬件格式综合前后检出。静态程序来自[同一修订的独立构建](https://github.com/DreamZora/xumi/actions/runs/53146815694)。
- [通道演练](https://github.com/DreamZora/xumi/actions/runs/53147351556)来自独立目录，只检查输入和成绩是否配对、公开反馈是否保密、越界能否拒绝。[三份脚本输入](rehearsal-attempts.jsonl)与[收卷记录](rehearsal-runs.jsonl)不计入正式样本。
