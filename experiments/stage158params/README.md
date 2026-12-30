# 可为零的次数和布尔开关

[组合电路](count.xdl)将八位输入加上常数 N，按 256 回绕。开关打开时再取每一位的反码。N=0 时不生成加法，false 时无需反相；两项都不引入状态，也不占用硬件配置引脚。

第 156 阶段 `4a0af7b5` 只接受模块正整数参数。[原写法](encoded.xdl)用 COUNT=N+1 和 LEVEL=1、2 编码。下列命令从仓库根运行，`BASE` 是该版普通优化构建。首行四组输入期望分别为 252、0、255、253；第二行拒绝零 COUNT；第三行在 1:17 拒绝 nat。

```sh
p=experiments/stage158params
"$BASE" "$p/encoded.xdl" -P COUNT=4 -P LEVEL=2 --sim "$p/input.jsonl"
"$BASE" "$p/encoded.xdl" -P COUNT=0
"$BASE" "$p/count.xdl"
```

候选需直接接受 N=0、3 和 INVERT=false、true 的交叉组合。保留正整数约束、类型错接、零位宽、共享子实例特化、覆盖与撤回的反例。跨领域对照用[限速与图像滤波](public/README.md)。
