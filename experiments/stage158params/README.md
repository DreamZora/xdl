# 可为零的次数和布尔开关

[组合电路](count.xum)将八位输入加上常数 N，按 256 回绕。开关打开时再取每一位的反码。N=0 时不生成加法，false 时无需反相；两项都不引入状态，也不占用硬件配置引脚。

第 156 阶段 `4a0af7b5` 只接受模块正整数参数。[原写法](encoded.xum)用 COUNT=N+1 和 LEVEL=1、2 编码。下列命令从仓库根运行，`BASE` 是该版普通优化构建。首行四组输入期望分别为 252、0、255、253；第二行拒绝零 COUNT；第三行在 1:17 拒绝 nat。

```sh
p=experiments/stage158params
"$BASE" "$p/encoded.xum" -P COUNT=4 -P LEVEL=2 --sim "$p/input.jsonl"
"$BASE" "$p/encoded.xum" -P COUNT=0
"$BASE" "$p/count.xum"
```

候选需直接接受 N=0、3 和 INVERT=false、true 的交叉组合。保留正整数约束、类型错接、零位宽、共享子实例特化、覆盖与撤回的反例。跨领域对照用[限速与图像滤波](public/README.md)。

## 用候选复测

仓库根下运行，`x` 指向普通构建。前两行分别核对四组回绕输入、三档配置；后两行应报 `E_PARAM`，改回 `-P INVERT=true -P N=3` 后重新通过。

```sh
p=experiments/stage158params
"$x" "$p/count.xum" -P INVERT=true -P N=3 --sim "$p/input.jsonl"
"$x" project "$p/xumi.toml" --matrix
"$x" "$p/count.xum" -P INVERT=1
"$x" "$p/count.xum" -P N=false
```

[隔离复测](__main__.py)用宿主 Python 3.10+、Linux bubblewrap、ldd 和 readelf 准备独立输入、核对结果。隔离进程只有本次程序、必要运行库和工程文件。

```sh
python3 -m experiments.stage158params "$x"
cargo test --locked --test value_parameters --test project_cli --test session_v1
```

四组配置各遍历 256 个输入。旧会话验证配置的 JSON 类型；V1 在同一 N 下切换开关，插入一次错误覆盖，撤回后比较四种输出和来源映射。[工程清单](xumi.toml)将原配置改为增加三次并反相，再恢复为无操作。故意把 true 写成 1 时，中间配置失败且不输出半份通过报告；还原清单，整份矩阵重新通过。详见[参数规则](../../docs/stage-158-params.md)。
