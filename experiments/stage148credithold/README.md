# 押金核销与器材借还

[判据](plan.md)　·　[第四轮任务](TASK.md)

从仓库根运行下面命令，在宿主机用 Python 3.10+ 的绝对序号模型产生三个槽的逐拍观察。XDL 解释与仿真本身只需要 `xdl` 和源文件、激励。

```sh
python3 -B -c 'from experiments.stage148credithold.oracle import generate; import json; print(*map(json.dumps,generate(3,5)[0]),sep="\n")' |
  target/release/xdl experiments/stage148credithold/plain/receipt.xdl --sim -
```

`room & lodge` 预留一项，`issued` 是本次分配的标签，无分配时为零。`reply` 返回标签、金额与标志，只有先前预留且尚未收到回执的标签可写，拒绝时 `rejected=1`。沿前 `valid & pay` 核销最早一项；满槽核销可同沿替换。未展示时输出为零。首沿复位，后续每个复位沿取消所有在途项，发放序号重新从零开始。外部不得把旧请求的回执送到复位后重用的编号。
