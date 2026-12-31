# 先查声明的端口，再核对每一次写入

从仓库根运行。下列用户命令只需要单个 `xumi`、示例和显式库根。选择依据和记录见[第 132 阶段](../../docs/stage-132.md)。

```sh
cargo build --locked --release
xumi=target/release/xumi
d=experiments/stage132
"$xumi" memory "$d/routing.xum" --library-root "$d/lib" --library-root stdlib
"$xumi" "$d/routing.xum" --library-root "$d/lib" --library-root stdlib --sim "$d/routing.jsonl"
"$xumi" memory "$d/dual_capture.xum"
"$xumi" "$d/dual_capture.xum" --events "$d/dual_capture.jsonl"
"$xumi" memory "$d/physical/dual_port.xum"
```

- [具名路由表](routing.xum)第 3 拍只写低四位，将 0xB5 改成 0xB8。读新得到 184，补码信用值 −8 触发 `drop`；第 4 拍停读保持。复位不清表，末拍为 177。
- [独立采集钟](dual_capture.xum)先向 34、35 写 171、205，第 8 个事件的行 17 读到 0xCDAB。把[输入](dual_capture.jsonl)最后一行的 `"mask":0` 改成 `"mask":1`，解释器在事件 8 报 `E_RAM_COLLISION`，只输出前七个事件。恢复零掩码即通过。
- [三像素行缓存](line_cache.xum)用 `-P BANKS=1` 合并，`-P BANKS=3` 拆开。改成 2 报 `E_DIV`。程序可能提示标准库缺当前参数的 `@verified` 声明；不阻止使用合法参数。

## 宿主复验

主机 Python 3.11+ 用于准备独立输入、核对输出和编排外部测试，需 Linux、bubblewrap、Yosys 0.52、Icarus 12.0 和 vvp。下列第一项用隔离空间运行 `xumi`，只挂载二进制、基础动态库、用户输入和指定库根；测试进程和综合工具留在外部。

```sh
python3 -m experiments.stage132 "$xumi" > target/stage132.json
diff -u "$d/results.json" target/stage132.json
cargo test --locked --test storage_ports --test storage_front
```

[参考模型](__main__.py)按逻辑分量逐位更新，用同一条轨迹检查解释器、各自语言模式单独解析的双 RTL 和两级网表的综合前后结果。包含 11 档 5,968 个事件，另核对隔离运行、缺库、非法分组、误跨域与恢复。含第 131 阶段基础类型实参的构建另跑 `python3 -m experiments.stage132.scalar "$xumi"`：同 538 个事件对照 [T=bit](bitstore.xum) 和[直接声明](flags.xum)。

- [双钟混宽与位流](device/README.md)：读写时钟和实际写掩码；另查门图的容量拒绝。
- [同钟双口与轮转仲裁](physical/README.md)：同址互补、重叠拒绝、重试及两块或四块 RAM 的写沿。[XC7 宏](physical/macro/README.md)保留模型失败。
- [两路采集与独立修改](hold/README.md)：两个游标、停读、静态禁用一路及同宽异名类型注错。
- [双页扫描](ownership/README.md)：另一次独立编辑及综合后逐字写选通检查。换页握手由外部控制。
