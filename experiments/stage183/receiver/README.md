# 分拣批次峰值：只在尾件被接收时发布

[接收端](peak_sink.sv)把重量和实际握手交给 [peak_port](peak_port.xum)。子模块 [peak_fold](peak_fold.xum) 保存当前组和上一完整组的最大重量，父模块给出一拍发布标志。只有沿前 `valid & ready` 才计入；相邻两组均只有一件时，可以连续两拍发布。同步高复位取消未结算组，清零已发布值和标志。

## 独立接入

在仓库根用已冻结的候选生成一个包含 `transfer` 断言的符号包。接收端只需包内的 `design.sv`、`checks.sv` 和本目录两份 SV，不需要 Xumi、Python 或原工程。

```sh
set -eu
d=experiments/stage183/receiver
w=$(mktemp -d)
xumi export "$d/peak_port.xum" --lib "$d/peak_fold.xum" --format sv \
    --parametric --require transfer --out "$w/ip"
cp "$d/peak_sink.sv" "$d/peak_tb.sv" "$w/"
cd "$w"
iverilog -g2012 -s tb -o sim -DPARAMETRIC -DXUMI_CHECK \
    ip/design.sv ip/checks.sv peak_sink.sv peak_tb.sv
vvp sim
```

[手写测试台](peak_tb.sv)同时例化 W=5、8、11。最后一档不在声明样本中，应提示但仍执行。各档 19 拍、37 个沿前或沿后观察点；在第 4、6、7、10、13、18 拍分别交付最高位单独为一的重量、1、0、全一、4、7。每档应有 15 次 `RULE … 110`，其余为复位或首次历史不足的 `000`。加 `-DSHORT` 只运行前两拍，应为 `UNTRIGGERED` 而非验证通过。换固定包时，导出将 `--parametric` 换成 `-P W=8`，接收将 `-DPARAMETRIC` 换成 `-DWIDTH=8`，监测文件为 `checks.v`。

## 按封存的原判据复查

[验收器](check.py)由 Actions 在 Linux x86-64 运行，宿主需要完整 Git 历史、Python 3.11+、bubblewrap、ldd 及[外部工具布局](../../stage170/README.md)。从仓库根执行：

```sh
python3 -B -m experiments.stage183.receiver.check "$x"
python3 -B -m experiments.stage183.receiver.check "$jit" --engine orc
```

生成端和接收端分别隔离。按[预登记](../plan.md)拒绝漏规则、W=0 和父子端口错宽；故意忽略就绪会在第 3 拍沿后提前发布，第 4 拍沿前触发断言。恢复后按独立账本核对真实引脚、原生规则、三份固定包和一份参数化包。四种具体输出和符号特化各自在综合前后检查全部引脚，关闭验证辅助代码时应只剩 `2 × W + 1` 位触发器。
