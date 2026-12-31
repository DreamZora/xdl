# 161 动态追踪公开判据

基线程序 `4a0af7b5`。在仓库根用绝对路径 `x` 运行：

```sh
d=experiments/stage161
"$x" "$d/lanes.xum" --events "$d/lanes.jsonl" --known-bits
"$x" assist "$d/lanes.xum" --events "$d/lanes.jsonl" --path q --event 10 --history 9
```

两个命令各检查 10 个事件。后者的静态候选可回到写数据表达式，却不知道具体哪一次写入产生了读出的每一位。独立预期：

- 第一行仅建立时钟电平，读数及选择器控制尚未知。第 2 个事件双域复位，不写入。第 4 个事件，来源 1 用掩码 240 写 171 到地址 1，第 5 个事件只应读出已知高半字节（值 160，已知掩码 240）。
- 第 6 个事件，来源 2 用掩码 15 写 53 到同一地址。第 8 个事件同时读地址 1 和写地址 2，地址 1 的结果是 `(171 & 240) | (53 & 15) = 165`。第 9 个事件读钟停在低电平，地址改为 2 不应改变归属。第 10 个事件来源 7 的写入必须被写域复位取消，不能清掉读域结果。
- [写入参考](writes.json)按事务标明来源、地址和预期写入位。错标来源、删除写使能、缩短窗口和首次未知均不能被报告为确定匹配。若第 8 个事件改为同时读写同一地址，须报 `E_RAM_COLLISION`；恢复后仍能重放。
- [压机](../../docs/measurements/ai-edits/guard/README.md)第 3 拍停采时，仅正确稿按照清空优先级写 0。故障稿保留第 2 拍的 9，直到第 4 拍沿后才在输出报错。应区分选择保持、自身复位和数值相同的有效采样。
- [流水核](rv/README.md)按控制与提交独立核对 x5 漏写和后继被丢弃。

## 用当前程序复验

先用上面的 `x` 和 `d`。现在从同一份输入直接查写入归属：

```sh
"$x" trace "$d/lanes.xum" --events "$d/lanes.jsonl" --path q --sample 10 --history 9 \
  --reference "$d/writes.json" --json
```

应看到第 8 个事件的读取来自第 6、4 个事件，分别贡献掩码 `0xf`、`0xf0`，而非第 8 个事件的另一次写入。改用 `--bit 7` 只保留高位来源。另查[流水核七拍漏写](rv/README.md#七拍定位漏写)与[报告字段](../../docs/stage-161.md)。

以下是开发用的隔离核验。需要 Linux、Python 3.10+、bubblewrap 和 ldd。宿主准备临时输入，沙箱只挂载编译器、所需系统运行库和输入目录。

```sh
python3 -B -m experiments.stage161 "$x"
python3 -B -m experiments.stage161.rv "$x"
```

第一条核对掩码、停采清空与精简审阅首差。按分支重放时用 `--reviewer /绝对路径/xumi` 单独指定第 160 阶段冻结程序产出首差，其余操作始终用指定的追踪程序执行。第二条按指令与总线交付核对写入。两组均包含拒绝、修改及恢复。另用 `cargo test --locked --test observation --test trace_cli --test trace_observed` 复查静态查询、快照和动态入口。
