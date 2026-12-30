# 标签装箱保留工程

用原生程序运行三项进、两项出的[手写模块](plain/carton.xdl)。首拍复位，第二拍将字节标签 0、8、1 一起投入，输出低两项、掩码 3，余下的 1 等到下一箱；第三拍接走两项，露出最后一项并给出掩码 1。

```sh
target/release/xdl experiments/stage148flowhold/plain/carton.xdl --sim - <<'JSON'
{"inputs":{"rst":1,"vi":0,"di":0,"keep":0,"finish":0,"ro":1},"expect":{"ri":1,"vo":0,"items":0,"present":0,"end_box":0,"amount":0}}
{"inputs":{"rst":0,"vi":1,"di":67584,"keep":7,"finish":1,"ro":1},"expect":{"ri":0,"vo":1,"items":2048,"present":3,"end_box":0,"amount":0}}
{"inputs":{"rst":0,"vi":0,"di":0,"keep":0,"finish":0,"ro":1},"expect":{"ri":1,"vo":1,"items":1,"present":1,"end_box":1,"amount":0}}
JSON
```

[预登记](plan.md) · [逐项参考模型](oracle.py) · [独立修改题](TASK.md)
