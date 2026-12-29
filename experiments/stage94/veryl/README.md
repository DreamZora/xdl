# Veryl 六题复测

从仓库根运行。Linux x86-64 上固定 [Veryl v0.23.0](https://github.com/veryl-lang/veryl/releases/tag/v0.23.0)（`4ed7171`，2026-12-02，[MIT 或 Apache-2.0](https://github.com/veryl-lang/veryl/blob/v0.23.0/COPYRIGHT)）。使用官方预编译 CLI、glibc 和 libgcc；不加载外部 Veryl 库。首次取包时 GitHub 的 latest API 返回 HTTP 403，改按固定发布标签直接下载：

```sh
v=target/stage94/veryl
mkdir -p "$v"
curl -fLsS https://github.com/veryl-lang/veryl/releases/download/v0.23.0/veryl-x86_64-linux.zip \
  -o "$v/veryl-x86_64-linux.zip"
```

离线时将上述 ZIP 放在同一路径，从下面开始。导出只用 shell 和 Veryl，公共回放使用 Python 3.10+、Icarus Verilog/vvp 12.0 和 Yosys 0.52。

```sh
v=target/stage94/veryl
python3 -m zipfile -e "$v/veryl-x86_64-linux.zip" "$v/bin"
chmod +x "$v/bin/veryl"
"$v/bin/veryl" --version
sh experiments/stage94/veryl/build.sh "$v/generated"
python3 -m experiments.stage94.check "$v/generated" --synth
```

## 实现和首差

[公共合同](../README.md)的 12 档共用六份 Veryl 源码（含空行 263 行）。[构建脚本](build.sh)另计 41 行，为每档写独立的 `projects/<id>/Veryl.toml`，通过 `$prop` 设定模块参数。Veryl 直接输出同名的 SV、源映射和文件清单。文件清单含绝对路径，换目录后请重建。固定结构与惯用写法共用同一实现，没有另设一组提速数据。

- [移位队列](fifo.veryl)按弹出后的保留项数选尾槽。首稿 `fifo0` 的第 37 行将“小于”误写成 `<`，构建报 `ParserError::SyntaxError`，位置 37:47 指向后面的 `{`；改为 `<:` 后通过。首轮完整 RTL 及综合后对照均无引脚差异。
- [乘加](mac.veryl)用有符号全积，累加器保留进位，取 `[S+:W + 2]`，等价于算术右移后取低位。寄存器只存截断值和有效位。
- [仲裁](arb.veryl)以独热指针和受阻授权各占 N 位，授权交付时才前移。[双域桥](cdc.veryl)以 `unsafe (cdc)` 标出共用复位和四个同步器的首级输入。两个本地释放、两组对端释放观察、请求和确认同步各两位，加两位翻转状态，共 14 位。事件回放不证明亚稳态裕量。
- [矩阵](array.veryl)用 `step` 索引行优先的定宽切片，无状态。[总线](bus.veryl)逐端点解码，各保存一字节，读清和写操作都要求实际应答；共用处理器、固件及应答寄存器不计入此模块。
