# F47　掩码覆盖与未知值

[旧文件](before/XMaskMerge.xdl)来自 `ef9672ee`，仅用来复核历史证据。用同一静态 RC1 程序运行[最小复现](../stage78lang/Masked.xdl)，分别给包内和当前库根。首事件旧值 X，写入 1，掩码 1。旧实现的合并值为 X，应为 1。变化标志无法确定，仍为 X。

```sh
kit=target/deliver/rc/dist/kit
for root in "$kit/stdlib" stdlib; do
    "$kit/xdl" experiments/stage78lang/Masked.xdl --library-root "$root" --events experiments/stage78lang/one.jsonl
done
```

验收以独立逐位选择为准。已知掩码严格取对应输入，旧位和新位相同且已知时，即使掩码未知也必须保留。变化标志按可行的旧值、新值和掩码的所有二态取值判断。穷举三输入各取 0、1、X 的组合。再用 13 的双引擎和四输出综合前后复测已知激励、最早错误和资源，保留 22 的真实调用。未知态的综合前验证与综合后实测分别记录。
