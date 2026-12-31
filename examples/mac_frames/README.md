# 逐字节收发以太网帧

从仓库根运行。三个配置分别检查最小帧、非对齐帧和单字节 CRC 更新。

```sh
xumi project examples/mac_frames/xumi.toml --matrix
```

[MacFrames](MacFrames.xum) 在上升沿采样，`rst` 同步取消收发。默认帧体 60 字节，包括地址、类型和数据，不含 8 字节前导与定界符、4 字节 FCS。每次例化固定一个长度。

- **发送**：沿前 `start & tx_ready` 接受请求，`pull` 为 1 时每拍取一个 `body`。检查 [short.jsonl](short.jsonl) 的第 2～73 拍：首帧的 FCS 为 `ea 2a 8c f8`，之后空闲 12 拍，第 86 拍开始第二帧。
- **接收**：`push` 只表示暂存 `received`，等 `dv` 撤销后再提交或丢弃。第一帧第 74 拍报 `rx_good`；第二帧的 FCS 翻转一位，第 158 拍报 `rx_bad`。
- **CRC**：[CrcByte](CrcByte.xum) 展开八步组合更新，字节内低位先行。[digits.jsonl](digits.jsonl) 从全 1 余数开始处理 ASCII `123456789`，最后取反得到 `0xcbf43926`。

改帧体长度时，计数器位宽、FCS 起点和帧间隔边界由编译器重新计算。下面生成 61 字节版本；[第 71～74 拍](body61.jsonl)的 FCS 为 `25 54 8d 29`，仍从最低字节开始。

```sh
d=examples/mac_frames
xumi "$d/MacFrames.xum" --lib "$d/CrcByte.xum" -P BODY_BYTES=61 --emit sv -o mac61.sv
```
