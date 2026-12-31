# 第 108 阶段：独立保留与配对修改

预登记 `77f902d1`，独立判据于 14:11:27 UTC 保存在本机隔离目录，先于候选 `39de55c6`。校准记录按仪表和审计两路独立记账，跟踪每个接受项的副本、握手、复位取消与排空。另一题把单工位派工牌改成两个可独立开关的站点。两个任务都要求复位期间立即屏蔽所有对外信号，并在同步复位沿清空，不能只看末值。

初始[派工模板](initial/dispatch.xum)在基线 `b9e43c1a` 即报 `E_RESET`：专用复位不能当数据。发题前按相同口径为两题增加外部普通输入 `active`，由调用方始终驱动为 `!rst`，用它组合屏蔽原有输出。原来的激励与预期均不变，未检验反相关系不成立的情形。该修正是测试接口要求，不能推断为组件自带组合屏蔽。

配对题先给库版，再给直接版。两份新会话分别只读 [TASK](edit/TASK.md)、[共同语法](edit/notes.md)、[初始模块](edit/dispatch.xum) 和所属臂说明（[显式](edit/plain.md)或[库](edit/library.md)）。仅可写一份模块，限 15 分钟。默认编译失败可按首条公开诊断再修改，最多三稿；编译成功即收卷，再揭示[独立判据](oracle.py)。[计时](answers/times.json)是发题前至写完文件的系统纳秒时间戳。精确模型修订与 token 不可观察。

## 重放

使用 `b9e43c1a` 的默认 release 和冻结于 `39de55c6` 的试用库，从仓库根运行。需要 Python 3.11+、Yosys 0.52、Icarus 12.0、nextpnr-ice40 0.9-3。iCE40 的模型和器件表不在 `/usr/share` 时设置 `XUMI_ICE_ROOT` 为包含 `share` 的工具目录，并提供 bubblewrap。

```sh
python3 -m experiments.stage108hold target/iteration-base > target/check-108-hold.json
diff -u experiments/stage108hold/results.json target/check-108-hold.json
```

[独立修改和校准结果](../../docs/stage-108-hold.md)列出两路交付、硬件代价与首差。每一档先跑显式事件，再单独综合并回放每种导出。另用生成的 SV 检查 iCE40 原始数字模型与单种子布局布线。
