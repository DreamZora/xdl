# 从系统记录定位 N4b 的历史崩溃

**最强的现场证据指向 vvp 通用事件池取空闲项时的一次无效读取。** 已在[独立的四态回放](vvp-allocator.md)里移除这条分配路径，仍用同一个仿真程序与五个插件核对 10,746 拍。历史进程的内存没有保存，无法确认第一次破坏链表的操作。不要把增大栈限额作为修复。

## 系统记录和工程归档如何对应

1. 从本机内核日志筛选 2026-12-20 到 2026-12-27 02:32（日志时区 UTC−08:00）的 vvp 故障，只有一条 general protection fault，时间为 12 月 27 日 02:24:09。按同一进程和时间对照 Apport，启动命令是 `vvp sim`，信号 11。程序来自单独解包的工具目录。记录显示 core 软限额为 0，Apport 忽略了不属于已安装包的程序。未找到该进程的内存转储。这里仅保存脱敏结果。
2. [N4b 归档说明](../experiments/n4b/hardware/README.md#完整回放)记录的进程、信号、工具版本和时间与之吻合。对应提交 `3c85b29` 为同日 02:31:32。系统记录缺少当时工作目录、输入摘要和用例名，所以这是高可信关联，无法用程序摘要唯一确认旧进程运行的配置。
3. 现场指令指针按映射基址和段偏移换算为 ELF 内偏移 `0xb4d7b`。工具目录中的 vvp 与从留存的 Ubuntu amd64 `iverilog 12.0-3` 安装包重新解出的文件逐字节相等。当前程序与 [Ubuntu 调试符号](https://debuginfod.ubuntu.com/buildid/92f73bacea0042c054ff078608df69ef93414888/debuginfo)的 Build ID 均为 `92f73bacea0042c054ff078608df69ef93414888`。这是对现存程序的校验，旧进程没有保存 Build ID。

## 如何独立核对源码位置

取得上面的调试文件，另将相同版本的 vvp 路径传给 `bin`。命令只读取文件，偏移不能套用到其他构建。

```sh
bin=$(command -v vvp)
dbg=target/extend/vvp/ubuntu.debug
sha256sum "$bin" "$dbg"
readelf -n "$bin" | grep 'Build ID'
readelf -n "$dbg" | grep 'Build ID'
nm -D -nC "$bin" | grep schedule_functor
readelf -wN -wL "$dbg" 2>/dev/null | grep -B4 -A4 0xb4d7b
objdump -d --start-address=0xb4d60 --stop-address=0xb4d85 "$bin"
```

| 对象 | SHA-256 |
| --- | --- |
| vvp | `e0a087a4906d5a9cd1b0b85c9b4c2081704c2c9bcd94f224437fc56b15fc440d` |
| 调试文件 | `9a4e68df933e9e37546bb1b829e1f45e911cbd9d52bfb90b68d057027881637f` |

动态符号 `schedule_functor(vvp_gen_event_s*)` 从 `0xb4d60` 开始。偏移 +27 的指令从刚取出的非空链表头读取下一项，行号表映射到 `vvp/slab.h:91`。可以交叉查看 Icarus v12 的[通用事件分配与回收](https://github.com/steveicarus/iverilog/blob/v12_0/vvp/schedule.cc#L519-L530)及[空闲项分配](https://github.com/steveicarus/iverilog/blob/v12_0/vvp/slab.h#L73-L93)。故障指令不访问栈。单凭这一行无法判断导致异常指针的更早事件，更不能把故障归到某个 Xumi 信号或外部插件。

## 交付处理

- [原程序复测和现场保留](vvp-review.md)将输入、插件、信号、限额、观察和输出放在同一份记录里。复查时先保留失败，然后用新目录重放。四次正常重放均未复现原信号。
- [本地四态替代路径](vvp-allocator.md)只在显式构建的副本上变更通用事件分配。用池容量、符号、事件计数、X/Z 反例和实际工程验证。未替换系统工具，原版若失败仍报告失败。两版都通过不能证明历史故障因这一变更消失。
- [独立二态对照](vvp-review.md)不依赖 vvp。它要求完整拍数，并验证早期和末拍反例。涉及未知位和高阻的判断仍走四态回放。
