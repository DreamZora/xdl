# 在第三个寄存器窗口只允许主机 1

从仓库根运行。两组 AXI4-Lite 引脚使用原来的[独立通道缓冲](../stage97/protocols/axi_lite/lib/io/inbox.xum)，各窗口各有一个[双主选择器](../stage151/fabric/lib/io/select_port.xum)。保留两窗时，两主能同时读版本号；换成三窗时，主机 0 读或写 `0x8000` 一页只会得到 DECERR，连读清动作也不会发给目标。

```sh
set -eu
x=target/release/xumi
d=experiments/stage166
out=$(mktemp -d)
"$x" regmap experiments/stage123/panel.toml --out "$out/banks"
set -- --lib "$out/banks/panel.xum" --library-root experiments/stage151/fabric/lib \
    --library-root experiments/stage97/protocols/axi_lite/lib
for n in two three; do
    "$x" expand "$d/fabric.xum.in" --config "$d/$n.toml" -o "$out/$n/fabric.xum" "$@"
    "$x" expand "$d/windows.h.in" --config "$d/$n.toml" -o "$out/$n/windows.h"
done
"$x" "$out/two/fabric.xum" "$@" --sim experiments/stage151/fabric/short.jsonl
"$x" "$out/three/fabric.xum" "$@" --sim "$d/restricted.jsonl"
"$x" "$out/three/fabric.xum" "$@" --emit sv -o "$out/three/fabric.sv"
```

[16 拍短测](restricted.jsonl)在第 2 拍置位 `0xa5` 并接收主机 0 的读清请求；第 3 拍返回 `DECERR`，直至第 8 拍接收应答，标志仍为 `0xa5`。主机 1 再读同一地址，第 14 拍才返回 `0xa5` 并清零。预期来自[独立合同](plan.md)。

- [两窗](two.toml)和[三窗](three.toml)共用[硬件模板](fabric.xum.in)及[软件模板](windows.h.in)。`BASE[i]` 是 32 字节对齐的基址，`ACCESS[i]` 的位 0 和 1 分别授权给主机 0 和 1（与 AWPROT/ARPROT 无关），`DOMAIN[i]=0` 表示总线时钟。禁止重叠、空权限或未知主机位。译码比较完整 32 位地址的高 27 位。
- `windows.h` 提供基址、许可掩码和时钟域。[寄存器表](../stage123/panel.toml)提供每个窗口内的偏移、有效位和副作用。例如同时包含 `windows.h` 与 `banks/panel.h` 后，第三窗的读清地址为 `WINDOW_2_BASE + PANEL_ERRORS_OFFSET`。窗口内非法偏移或写只读寄存器返回 SLVERR。
- 每主最多发出一笔操作，在接受响应前保存所属方向与结果。目标等待时保持选择；只有 `req & ready` 且不在复位才执行。全体共用同步高复位。复位取消未完成操作，不能据此判定已发生的副作用消失。
- `MONITOR=1` 为每主增加独立在途位和黏住至复位的 `m0_violation` / `m1_violation`。它检查重复发射、同拍发往多个窗口、禁止发射、错窗或重复完成，不核对响应数据。改表或在两条 `expand` 命令均加 `-P MONITOR=0` 即可去掉监测器与两根输出。重新核对时用相同参数追加 `--check`。

## 独立复测

宿主用 Python 3.10+、Linux bubblewrap、C11 编译器、Icarus 12 和 Yosys 0.52。从原始配置在隔离环境生成，分开检查 C 地址、目标操作、握手、反例与综合成本。三档各 1,399 拍；省略 `--jit` 不验静态 ORC，`--simulation-only` 跳过外部硬件回放。

```sh
python3 -B -m experiments.stage166.check "$x" --jit "$jit"
```

末项 `DOMAIN=1` 可接入[独立时钟目标](../stage167/README.md)，需额外指定远端模块和邮箱库根。其他窗口保留总线时钟。
