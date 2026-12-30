# 把短包送过两个时钟域

输入一条两拍的包，第二拍带 `LAST=1`、`KEEP=0`。传输每组三项，工程主动补一项；输出保留两次真实交付，不能丢末拍或多交付一次填充。运行[短例](short.jsonl)只需原生程序和显式试用根：

```sh
x=target/release/xdl
d=experiments/stage140stream
"$x" "$d/packets.xdl" --lib "$d/transport.xdl" --library-root "$d/lib" --events "$d/short.jsonl"
```

按上升沿前的握手判断接受与交付。`after` 表示当前输入事件生效后的引脚。第 9、11 个事件接受 12、42；第 13 个事件后补齐，`batch_in = 1292 + 1578 × 2048 = 3233036`。第 23 个事件停顿，25 和 27 分别交付首、末项。第 27 个事件后输出无效。

[分包工程](packets.xdl)在单字节接口上用 `present` 区分填充和真实拍。[音频工程](audio.xdl)跨域保留补码样本；接收时累计负样本，停顿期间不重复计数。两者共用[同一传输模块](transport.xdl)。按 `Batch[N]` 从低位到高位成组，接收端按相同顺序取回。不使用标准组件时，可将上面命令的 `--lib` 参数改为 `"$d/plain/transport.xdl"` 并省略库根。

## 完整复测

在仓库根执行。Python 3.11+ 仅作宿主参考，需要 Linux x86-64、Bubblewrap、Icarus Verilog 12.0、vvp、Yosys 0.52。正式根模式只在临时目录变更导入键，不把两套同名组件混在一起。

```sh
python3 -m experiments.stage140stream "$x"
python3 -m experiments.stage140stream "$x" --library-root stdlib
```

[独立判据](traffic.py)根据接受和交付的绝对序号及两级观察历史更新队列，不使用硬件指针。两个宽探针分别检查分组与跨域后的顺序，避免相反方向的错误互相抵消。[复测程序](__main__.py)每种配置输出一行 JSON，含逐项收发、取消、硬件资源与默认规模下的故障首差。两种 RTL 按各自语言解析；两级 RTLIL 独立读入。每项分别核对综合前后行为。隔离环境只挂载程序、基础系统运行库和临时工程，检查漏传库根、非法参数、恢复和实际回放。

[验收、代价和适用范围](../../docs/stage-140-stream.md)
