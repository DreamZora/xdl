---
name: xdl
description: 编写、修改、调试 XDL 硬件电路与 xdl.toml 工程，使用 xdl 编译、仿真和导出 RTL/网表。非 Xilinx Design Language。
---

# XDL

用工程指定的 `xdl`。按任务选一条；已给的源码和首差足够时直接修改，不重读文件或整份激励。只解释时不改文件。

- **新建**：先定端口、位宽、时钟、复位和延迟。普通子模块传 `--lib child.xdl`。同步单钟用 `xdl top.xdl --sim test.jsonl`；多钟用 `--events` 给全电平。
- **扩展**：检查调用点，区分共享定义与单实例。按独立新预期验证，并保留未改支路。
- **修复**：从首个错误拍、相位和信号逆查驱动。优先修最早的偏差，重放原反例和正常输入。
- **重构**：同一输入比较沿前交付、沿后状态与延迟。用 `xdl diff old.xdl new.xdl` 核对接线和状态预算，结构差异不证明行为等价。

## 常用写法

```xdl
module tag_word[W: pos = 4, MARK: bool = true](in d: uint[W], out q: uint[W + 1]) {
    if MARK { let tag = bit_at(d, W - 1) } else { let tag: bit = 0 }
    drive q = cat(tag, d)
}
```

静态 `if` 分支用 `let`，`reg` 写在 `sync` 开头，`next`、`drive` 留在分支外。信号选择用 `sel ? a : b`。整数取位用 `bit_at(d, i)`，i 为静态下标；切片 `slice(d, hi, lo)` 含两端。`+%` 回绕，`+&` 留进位，`smul` 取补码全积。`nat` 含零；`bool` 不用 0/1 代替。

避开保留字 `low`、`high`、`step`、`send`、`accept`。`!` 只反转 `bit`，多位字与全 1 掩码异或。同沿读旧值，每个寄存器一条 `next`。握手看沿前的 `valid & ready`。

按需查 `xdl explain E_NAME`、[算术和生成](references/language.md)、[工程、库和 Xmake](references/compiler.md)、[流接线](references/chains.md)、[RTL 交付](references/export.md)、[调试](references/debug.md)、[时钟与存储](references/clocking.md)或[分频灯](assets/blink/blink.xdl)。
