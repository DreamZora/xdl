# 只给回执增加一个反压槽

[第 167 阶段](../../stage167/README.md)的远端目标只有一笔在途操作，所以正常交易不足以判断返回路径能否再容纳一笔数据。[本例](reply.json)在 33 位邮箱后增加 `cut[MODE = 2]`，让接收端的停顿不直接传回邮箱。错误位和 32 位读数一起保存。

## 用一个 xumi 接入

从仓库根运行。前两条 `wiring` 命令分别检查手写对照和生成计划，`emit` 只输出明确指定的连接。把 [remote.xum](../../stage167/remote.xum) 复制到临时目录，只改 `response` 的被调模块。下例用 `sed` 演示这一次文本编辑，所有接口实参保留原名。

```sh
set -eu
x=target/release/xumi
d=experiments/stage169/response
old=experiments/stage167
out=$(mktemp -d)
set -- --library-root stdlib --library-root "$old/lib"
"$x" wiring check "$d/reply.json" "$d/reply_path.xum" "$@"
"$x" wiring plan "$d/reply.json" "$@"
"$x" wiring emit "$d/reply.json" chain "$@" > "$out/reply_path.xum"
"$x" wiring check "$d/reply.json" "$out/reply_path.xum" "$@"

sed 's/inst response = handoff\.mailbox\[W = 33\]/inst response = reply_path/' \
    "$old/remote.xum" > "$out/remote.xum"
"$x" regmap experiments/stage123/panel.toml --out "$out/banks"
set -- "$@" --lib "$out/reply_path.xum" --lib "$out/remote.xum" --lib "$out/banks/panel.xum" \
    --library-root experiments/stage151/fabric/lib --library-root experiments/stage97/protocols/axi_lite/lib
"$x" expand experiments/stage166/fabric.xum.in --config "$old/cross.toml" -o "$out/fabric.xum" "$@"
"$x" "$out/fabric.xum" "$@" --events "$old/short.jsonl"
```

手写和生成版的返回路径均为 73 + 34 = 107 位状态。短测共 62 个事件，从首次复位沿开始核对其中 61 个。两侧仍需[协调复位](../../stage167/README.md#逐笔核对)。

## 验证长阻塞和组合路径

[独立端口日历](probe.py)固定发送 8 笔，分两次测试：下游始终就绪，或先挡住出口 20 拍。按[预登记合同](plan.md)应在沿 0、7 接受前两笔，沿 20、21 连续交付。把 `MODE` 改为 4 后，互连仍可正确完成原来的读写，但独立探测会在第 16 个事件发现 `src_ready` 没有恢复，第二笔要等到沿 23。接线检查也能将错误定位到 `reply_path.spill.MODE`。

手写和生成版均对照原邮箱的 10 个 RTL 引脚检查顺序、方向与位宽，分别核对[原测试记录](../../stage167/results.json)的全部交易时刻。复验脚本由宿主 Python 3.10+ 编排，使用 Linux bubblewrap、Icarus 12、Yosys 0.52。独立目录只提供单个编译器、显式输入和库。指定 `--jit` 另验静态 ORC，`--simulation-only` 则省略双 RTL、字级及门级 RTLIL 综合前后检查。

```sh
python3 -B -m experiments.stage169.response "$x" --jit "$jit"
```
