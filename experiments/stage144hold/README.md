# 检票牌镜像、逐项替换与地址清除

从仓库根运行，`x` 指向默认程序。对照[检票牌原写法](original/board.xum)，先整体翻转，再暂停并清除最低字节。第 3、4 拍输出分别是 569311141792、569311141632。

```sh
d=experiments/stage144hold
"$x" "$d/original/board.xum" --sim "$d/board.jsonl"
```

[预期、故障与独立修改判据](spec.md)在 `1f1adda8` 固定。基线重放用第 143 阶段静态程序及宿主 Python 3.11+、Linux、bubblewrap、Yosys、Icarus 和 vvp：

```sh
python3 -B -m experiments.stage144hold "$old" --baseline --static-orc
```

`--simulation-only` 不跑硬件回放。双引擎检查时，动态 ORC 构建用 `--orc`，静态程序用 `--static-orc` 另在隔离环境实测。普通程序不指定这两项，只检查解释执行。Python 只用于独立对照，检票牌本身直接使用 `xumi`。

## 复测候选和两份独立首稿

```sh
d=experiments/stage144hold
"$x" "$d/parallel/board.xum" --sim "$d/board.jsonl"
python3 -B -m experiments.stage144hold "$x" >target/hold144.json
python3 -B -m experiments.stage144hold "$jit" --static-orc --simulation-only
```

[原写法](original/board.xum)与[新写法](parallel/board.xum)均以相同参数生成检票牌。将第一条命令的输入换成 `"$d/answers/parallel/first.xdl" --sim "$d/edit/public.jsonl"` 即可单独运行面板题。V1 会话复核改参、恢复、首差和产物；两种 RTL 单独解析后加载测试台，两级 RTLIL 用 Yosys 转为 Verilog，四种输出另做通用综合后重放。硬件检查按每档改写默认参数，不修改逻辑。

基线存档 [baseline.json](baseline.json) 对应 `3f2e46a8` 静态程序，候选存档 [results.json](results.json) 对应 `82bd2bf0` 的普通构建。后续 IR 优化会影响节点数；检查器以独立轨迹、类型与实际通用成本验收，不把旧的节点数当作要求。详见[两轮结果](../../docs/stage-144-hold.md)。
