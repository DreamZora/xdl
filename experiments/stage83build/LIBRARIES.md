# 标准库兼容范围

本包的 14 组普通 XDL 库共导出 45 个组件。1.0.0-rc.2 的兼容范围限以下三个组件指定参数下的端口和已知输入行为。其余 42 个组件及未列参数继续试用，按 `release.json` 的修订和摘要锁定。兼容范围不保证资源数、频率或物理时序。

## std.flow.XStored

W=1…16，默认 W=8。首次同步复位后适用。在调用文件写 `import std.flow`，在同步块用 `flow.XStored[W = 8]`。从解包根目录试跑以下示例。它把单槽接到仍在试用的 XFifo，正常结束时检查通过 10 个样本。

```sh
./xdl examples/std/StoredFifo.xdl --library-root stdlib --sim examples/std/StoredFifo.jsonl
```

- 输入为时钟 `clk`、高有效同步复位 `rst`、`valid_in`、W 位 `data_in` 和 `ready_out`。输出为 `ready_in`、`valid_out` 和 W 位 `data_out`。除时钟和数据外均为一位。
- 上升沿按沿前有效且就绪分别接收与交付。复位优先，取消本沿传输，清空占用及数据。首次复位前不保证引脚值。受阻时发送方保持有效和整字。
- W+1 位状态，无直通。接收后最早下一上升沿交付，满槽可同沿出旧入新。`ready_out` 到 `ready_in` 有组合路径。空槽仍暴露末次接收值，需要空时为零请用 `valid_out` 屏蔽。

## std.numeric.XExtend 与 std.numeric.XNarrow

两者均为无状态组合电路。输入稳定后同相位可读，无时钟、复位、握手或存储副作用。调用方决定采样时机。写 `import std.numeric as Q` 并给出 `--library-root stdlib`，例如 `Q.XExtend[W = 8, E = 3]`。请显式给出下列参数，默认组合仍在试用。

- XExtend 的 (W,E) 为 (8,3)、(16,3)。`data_in` 宽 W 位，`zero_ext` 与 `sign_ext` 均保留低 W 位，高 E 位分别补零和复制最高输入位。
- XNarrow 的 (W,N) 为 (9,8)、(13,8)。`low_bits` 保留 `data_in` 的低 8 位，`saturated` 将 W 位补码截限到 −128…127 后用 8 位补码表示，`clipped` 仅在越界时置位。实际逻辑代价随调用方式和目标变化，资源敏感路径应保留直写对照。

## 升级与撤回

升级前保留旧程序、库、工程和激励。在副本中一起替换旧 Trial 导入、调用名和绑定，移除同一实现的旧 `--lib`。同一源码不能同时由两个库声明拥有。复跑原激励，核对复位、停顿、同拍替换和空槽数据。若不同，切回整套旧副本。工程自定义库及扩展包仍须逐项显式指定。
