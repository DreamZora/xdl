# 按端点、容量与时钟选择传输模块

## 旧行为与独立判据

在 [pair.xum](pair.xum) 中，`a` 经过 N 级流水传到 `x`，`b` 直连 `y`。三个连接共九条接收线。只按旧合同查正反向来源，N 从 3 改为 2 不会改变这些接线；实际容量和空载延迟各少一。基线 `1930cb20`，程序 `3f2e46a8`：

```sh
d=experiments/stage150
old=$(mktemp)
jq 'del(.stream)' "$d/pair.json" > "$old"
"$x" wiring check "$old" "$d/pair.xum" --library-root stdlib -P N=2
```

新判据：独立声明 [pair.json](pair.json) 的源、宿、两端时钟、复位、位宽、最小接纳量和无背压延迟。正向载荷或反向就绪错接应定位源位置。保持接线不变，仅缩减容量、加长延迟、修改时钟或端点宽度也必须拒绝，改回后恢复。不同端点的同宽误接不可凭最后数据值判定。

用 [local.json](local.json) 在同宽同钟下比较 3 级流水和 3 槽 FIFO：接纳量都是 3，持续供数时首笔交付分别距接受 3 拍和 1 拍。用 [cross.json](cross.json) 检查双钟跨域，两端均上升沿、异步断言和同步释放，深度 4。查可见延迟、存储和同步状态，不推断物理时序。只有明确选择一个满足要求的方案后才能生成 Xumi。

## 选方案、复查和撤回

从仓库根运行。使用支持方向接口的开发版程序；选择适配器不需要外部工具。

```sh
x=target/debug/xumi
d=experiments/stage150
out=$(mktemp -d)
"$x" wiring plan "$d/local.json" --library-root stdlib
"$x" wiring emit "$d/local.json" fifo --library-root stdlib >"$out/queue.xum"
"$x" wiring check "$d/local.json" "$out/queue.xum" --library-root stdlib
"$x" wiring check "$d/pair.json" "$d/pair.xum" --library-root stdlib -P N=2
"$x" wiring check "$d/pair.json" "$d/pair.xum" --library-root stdlib -P N=3
```

只有 N=2 的命令应返回 1，报出 `pair.a -> pair.x` 接收两笔后不能继续。N=3 恢复九条静态检查和两次独立的容量、延迟探测。[合同说明](../../docs/stage-150.md)区分最小接纳量、实际声明状态和综合结果。

## 隔离验收

宿主为 Linux、Python 3.10+ 标准库及 bubblewrap。普通程序需要系统运行库。按[解包说明](../stage136delivery/README.md)取 `kit/xumi` 和 `kit/stdlib`：

```sh
python3 -m experiments.stage150 "$kit/xumi" --library-root "$kit/stdlib"
```

静态 ORC 程序在同一命令末尾加 `--static-orc`，不挂载系统库，另查显式 ORC 结果。仅把程序、标准库和临时输入提供给隔离区。核对规划、显式生成、重查、`xumi diff`、缺库、错路、改钟、退化与恢复。8→24、24→8 两种转换分别在同钟与双钟上各用 208 个事件，以六个独立字节检查先发低位。完整三模块四种硬件路径、错误输入及回放见[硬件对照](physical/README.md)。
