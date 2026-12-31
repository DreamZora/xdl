# 第 162 阶段：只改一个实例，还是改两个调用方

起点 `becf9812`。使用第 156 阶段普通程序 `4a0af7b5`，从本目录执行：

```sh
"$x" panel.xum --lib capture.xum --lib monitor.xum --sim start.jsonl
"$x" panel.xum --lib capture.xum --lib monitor.xum --sim local.jsonl
"$x" panel.xum --lib capture.xum --lib monitor.xum --sim shared.jsonl
```

原工程通过 4 拍。第二、三条均在第 2 拍沿后失败：分别是 `right`、`left` 应为 0，实际 1。旧 `editor` 只有排版和 LSP，没有按实例或端口生成这些草稿的入口。

- [单处](local.json)：只反转右路的有效电平。左路和监视器端口不变，寄存器仍为两个一位值。
- [共享](shared.json)：两路各有独立的高有效同步清空。新端口要在两个调用点接好，局部选择写在寄存器更新前。交换同宽的清空线仍能编译，但违反接线合同，行为也在第 2 拍出错。
- 两种方案都要求沿前观察上次状态，复位优先；更新后 `any` 是两个输出的或。使用分开的原始工程，撤回后必须还原全部字节和原有行为。保留注释、换行、未改文件；过期版本、重名、遗漏调用、未展开分支和不可修改的依赖须拒绝整批变更。

## 在只读工程中复验

在仓库根运行。宿主需 Linux、Bash、jq、bubblewrap 和 ldd。只给隔离环境挂载所选的一个 `xumi`、必要运行库和只读工程，不挂载仓库或 Python。第二条命令需要带 LLVM ORC 的程序。

```sh
bash experiments/stage162/recheck.sh "$x"
bash experiments/stage162/recheck.sh "$jit" orc
```

[脚本](recheck.sh)将返回的 `overlays` 直接用于 V1；宿主再将草稿复制进私有工作区做干净重建，比较两种 RTL、两级 RTLIL 和逐拍轨迹。已采用的草稿使旧请求过期；反向请求应恢复原始版本和全部文件。交换清空线时必须没有部分输出。

[联合配置题](typed/update.json)在输出后例化，先驱动 `span` 再静态选择输入极性。将计数从 0 改为 3、反相从 false 改为 true，并在静态绑定与第二个输出之间引入 `let qualified = sensed & take`。独立穷举两位输入：`direct = sample` 不变，`span = 3`，仅当 `sample=0, en=1` 时 `flagged` 为 1。额外检查 `N_UNVERIFIED_PARAMS`、布尔错传 0 和自然数错传 false，以及撤回后的四种输出。

同一脚本还将共享草稿交给[审阅会话](../../docs/stage-159.md)，使用自己的计划和快照核对两条清空来源、两位状态上限和整条轨迹。随后在隔离环境让 LSP 客户端打开两份源文件；只改叶模块的未保存注释，原来的跨文件编辑请求就应返回 `-32801`，没有 `documentChanges`。
