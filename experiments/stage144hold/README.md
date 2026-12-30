# 检票牌镜像、逐项替换与地址清除

从仓库根运行，`x` 指向默认程序。对照[检票牌原写法](original/board.xdl)，先整体翻转，再暂停并清除最低字节。第 3、4 拍输出分别是 569311141792、569311141632。

```sh
d=experiments/stage144hold
"$x" "$d/original/board.xdl" --sim "$d/board.jsonl"
```

[预期、故障与独立修改判据](spec.md)在 `1f1adda8` 固定。基线重放用第 143 阶段静态程序及宿主 Python 3.11+、Linux、bubblewrap、Yosys、Icarus 和 vvp：

```sh
python3 -B -m experiments.stage144hold "$old" --baseline --static-orc
```

`--simulation-only` 不跑硬件回放。双引擎检查时，动态 ORC 构建用 `--orc`，静态程序用 `--static-orc` 另在隔离环境实测。普通程序不指定这两项，只检查解释执行。Python 只用于独立对照，检票牌本身直接使用 `xdl`。
