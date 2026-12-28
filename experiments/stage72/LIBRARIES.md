# 标准库兼容范围

本包的 14 组普通 XDL 库共导出 45 个组件。**仅 `std.flow.XStored` 的 W=1…16、首次同步复位后、已知输入下的行为纳入兼容范围**。默认 W=8。其余 44 个组件及更宽的 XStored 继续试用，按 `release.json` 的修订和摘要锁定。兼容范围不保证资源数、频率或物理时序。

在调用文件写 `import std.flow`，在同步块用 `flow.XStored[W = 8]`。从解包根目录试跑以下示例。它把单槽接到仍在试用的 XFifo，正常结束时检查通过 10 个样本。

```sh
./xdl examples/std/StoredFifo.xdl --library-root stdlib --sim examples/std/StoredFifo.jsonl
```

- 输入为时钟 `clk`、高有效同步复位 `rst`、`valid_in`、W 位 `data_in` 和 `ready_out`。输出为 `ready_in`、`valid_out` 和 W 位 `data_out`。除时钟和数据外均为一位。
- 上升沿按沿前有效且就绪分别接收与交付。复位优先，取消本沿传输，清空占用及数据。首次复位前不保证引脚值。受阻时发送方保持有效和整字。
- W+1 位状态，无直通。接收后最早下一上升沿交付，满槽可同沿出旧入新。`ready_out` 到 `ready_in` 有组合路径。空槽仍暴露末次接收值，需要空时为零请用 `valid_out` 屏蔽。

升级前保留旧程序、库、工程和激励。在副本中一起替换旧 Trial 导入、调用名和绑定，移除同一实现的旧 `--lib`。同一源码不能同时由两个库声明拥有。复跑原激励，核对复位、停顿、同拍替换和空槽数据。若不同，切回整套旧副本。工程自定义库及扩展包仍须逐项显式指定。
