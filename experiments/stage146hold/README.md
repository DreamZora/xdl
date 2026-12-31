# 变延迟回执与取消

[desk.xum](desk.xum) 在上升沿接受请求。接收沿为 K 时，快票在 K+1 拍沿前可确认，慢票在 K+4 拍沿前可确认。显示票号与外部回送的 `receipt` 相同且 `grant=1` 才交付；每次交付观察沿前的 `result`。复位和清空取消未交付请求。[预登记](plan.md)包含先发慢票、后发快票的乱序反例。

[绝对日期模型](oracle.py)只用于宿主独立检查。从仓库根用 Python 3.10+ 和带 ORC 的开发版程序核对接入测试台前的 286 拍：

```sh
python3 -m experiments.stage146hold.oracle "$jit"
```

它使用固定前缀和 Python 种子 146 生成的 256 拍独立激励，检查解释器及 ORC 的输入、首拍复位、沿前与沿后引脚。第 8 拍接收 3，第 9 拍接收 18，第 10 拍不准确认，之后先交 18 再交 3；第 15 拍取消两个 7，第 17 拍复位取消 8；第 18、19 拍分别接收相同的 17，后续必须确认两次。

接入候选的[本机计划](desk.toml)使用同样的 22 拍前缀；随机段由 `xumi` 自己从种子 146 驱动 256 拍，回执始终来自上拍沿后可见的 `ticket`。最后 8 拍只在上一拍显示请求时允许交付，末尾必须排空。两个交叉分别按有发起请求和正在显示的沿筛选，各四个覆盖箱。

## 直接执行本机测试台

从仓库根运行，`x` 为带 `bench` 的开发版程序。正常报告的 `scores.tickets` 是 62 笔接受、59 笔确认、3 笔取消、0 笔在途。下面的错序检查故意将乱序通道当作 FIFO，退出 1，复现成功退出 0。

```sh
d=experiments/stage146hold
"$x" bench "$d/desk.xum" --plan "$d/desk.toml"
work=$(mktemp -d)
sed 's/order = "any"/order = "fifo"/' "$d/desk.toml" > "$work/fifo.toml"
"$x" bench "$d/desk.xum" --plan "$work/fifo.toml" --shrink > "$work/failure.json" || test "$?" = 1
"$x" bench "$d/desk.xum" --plan "$work/fifo.toml" --replay "$work/failure.json"
```

完整复核需 Linux、Python 3.10+、bubblewrap、ldd 和 readelf，宿主只向隔离程序传被测文件与运行库。用 `python3 -m experiments.stage146hold "$x"` 核对解释器；若程序启用 LLVM，加 `--orc` 一次核对两个引擎。固定前缀、受约束的随机段、排空、无发起、三种反例和修改后重放均由同一[宿主检查器](__main__.py)验证。[实测结果](../../docs/stage-146-hold.md)。
