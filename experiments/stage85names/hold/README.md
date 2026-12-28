# 第 85 阶段独立保留工程

`fixture.json` 按仓库相对路径和 SHA-256 固定四个原文件。使用默认参数和清单中的 `--lib` 顺序，`target/p83build/one/dist/kit/xdl`（SHA-256 `d3f70c13a2e76ab85630cdb56ab18d46b273fb8967235b4464258d97619c4168`）已导出 netmap、sv、v、rtlil、gates。`--verify-map` 单独检查和附带四份输出检查均通过。

仅在临时副本中按 `uses` 将 `offer` 改为 `send`。坐标是原文从 1 起算的行和起始列，覆盖 Grant 的输出声明、驱动和父模块的两处成员引用。父模块自身的同名输出声明和驱动左端保持不变。`--emit ir` 退出码为 1，标准输出为空，首个 E_NAME 位于父模块的 UART 输入接线处，原文见 `error`。
