# 从半字节流校验一帧

将这个目录复制到任意空目录，准备 Linux x86-64 版 `xdl`、GNU Make、`/bin/sh`、`mkdir` 和 `rm`。进入复制后的目录。下面假定已将可信的 `xdl` 放在该目录里。也可将变量改为解包后可执行文件的绝对路径。

```sh
export XDL="$PWD/xdl"
make
cat build/trace.jsonl
make MODE=odd
make MODE=even
```

默认用偶校验。每次构建先核对 12 拍轨迹，通过后输出逻辑和绑定后的 `.v`、`.sv`、来源图和绑定报告。只在本次 `make` 成功且 `build/verified` 存在时使用结果。失败后可能留下旧文件或前几拍轨迹。单个目录一次只跑一个 Make 命令。

## 读电路

`src/FrameCheck.xdl` 在时钟上升沿同步复位，复位丢弃未完成帧并清除两个输出。其他沿仅在 `valid` 和 `ready` 同时为 1 时接收四位 `data`。接收 `last=1` 的数据时，一并检查该帧的 `parity`。偶校验要求全帧数据和校验位里 1 的总数为偶数，奇校验相反。校验位只在最后一项有意义。沿后 `done` 指示这一拍完成帧，`bad` 保留最近完成帧的校验错误。连续两帧可以在相邻两拍完成。

- `src/Fold.xdl` 是用 `--lib` 传入的普通模块。顶层还需要一个用户库和一个工程自带的器件包。
- `libs/even` 与 `libs/odd` 各自提供同名 `demo.parity`。Make 的 `MODE` 同时选择给 `--library-root` 的目录与自检输入。自定义路径可设置 `ROOT` 和 `VECTORS`。用户库和顶层需通过自己的版本管理固定。
- `status` 是显式 `--extension` 目录。逻辑状态单元位于 `status/HeldBit.xdl`，器件 `bench` 的独立模型为 `status/StatusCell.v`。物理 RTL 需要配套模型。解释器只跑 XDL，正常返回并不验证这个模型。同步复位优先于写使能。物理时序未验证。

## 直接用命令行

```sh
"$XDL" src/FrameCheck.xdl --lib src/Fold.xdl --library-root libs/even \
    --extension status --extension-lock status.lock --sim vectors/even.jsonl
"$XDL" src/FrameCheck.xdl --lib src/Fold.xdl --library-root libs/even \
    --extension status --extension-lock status.lock --device bench --emit binding
```

从 `build/binding.json` 的 `instances["FrameCheck.verdict"]` 查具体实例。`connections` 对应 `logical.v` 与 `logical.sv`。查 `bound.v` 和 `bound.sv` 时用 `bound_connections` 定位逻辑端口，`rtl_line` 和 `sv_line` 定位物理单元。

## 验证失败后恢复

用 `make EXTRA_ROOT=libs/odd` 同时提供两个根，预期在顶层第 1 行报告 `E_LIBRARY`。用 `make ROOT=libs/odd MODE=even` 故意让库和向量不匹配，预期在第 4 拍报告 `bad` 不同。再次 `make` 即可恢复默认配置。

只有在确认扩展包的全部改动后才单独运行 `make lock`，检查 `status.lock` 的变化，再运行 `make`。回退时一起恢复 `status/` 内容和原锁。更改外部模型后还应独立回放两份绑定 RTL。
