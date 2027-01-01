# 第 104 阶段：公开补码运算对照

保留[第 95 阶段的控制器、乘加与量化判据](../stage95/signed/README.md)，换成开发基线和本轮候选，不重放旧独立题。输入、输出、位序和采样相位均沿用原题。两份旧的乘加输出都截掉了符号扩展位，注入乘积零扩展并不能改变这两个输出。

- [order](order.xum) 用有符号比较控制选小与选大，另外检查回绕减、左移和按位重复。1、3 位穷举两个有符号输入和全部八位移位量；65、129 位抽边界。
- [scale](scale.xum) 在截断前把乘加结果送到引脚，同时显式调用取偶与饱和组件。穷举 1、3 位各个操作数和完整偏置，用 Python 有理数比较取偶与截限目标。单比特补码只有 −1 和 0，乘积不可能为负；三位档必须观察到错误补零，不能只核对裁剪后的结果。按类型检查有符号顶层和无符号库模块共存时的 IR 标识。

以下命令复测更名前的历史结果。请先用 `git worktree add --detach .worktrees/replay/104-7eaade15 7eaade15` 检出迁移前的脚本与输入，在该独立目录中按原修订执行。

从仓库根运行，需两个默认 release 程序、Python 3.10+、Icarus 和 Yosys。默认逐项核对[公开结果](results.json)，加 `--record 新文件路径` 可另存本轮结果。完整历史和离线 Cargo 依赖已准备好时，可在临时目录复建两个程序：

```sh
work=$(mktemp -d)
for rev in b9e43c1a b2a5c61f; do
    mkdir "$work/$rev"
    git archive "$rev" Cargo.toml Cargo.lock build.rs src examples | tar -x -C "$work/$rev"
    cargo build --locked --offline --release --bin xdl --manifest-path "$work/$rev/Cargo.toml"
done
python3 -m experiments.stage104 "$work/b9e43c1a/target/release/xdl" "$work/b2a5c61f/target/release/xdl"
```

## 重现左右次序引起的未知位差异

首个开发程序尚未提交时，只有右侧为零的比较优化成符号判断。[首次差异](first.json)中，`right` 表示零在右边，`left` 表示零在左边。以 `b2a5c61f` 的编译器去掉 `signed_order` 中把左侧零换到右侧的分支，可在临时副本中恢复这个行为。仅对该修订使用以下行号。

```sh
src=$(mktemp -d)
git archive b2a5c61f Cargo.toml Cargo.lock build.rs src examples | tar -x -C "$src"
sed -i '320,331d' "$src/src/elab/expr.rs"
cargo build --locked --offline --release --bin xdl --manifest-path "$src/Cargo.toml"
python3 - "$src/target/release/xdl" <<'PY'
import json, sys
from pathlib import Path
from tempfile import TemporaryDirectory
from experiments.stage104.__main__ import HERE, compare_zero

with TemporaryDirectory() as tmp:
    first = compare_zero(Path(tmp), Path(sys.argv[1]).resolve())
    assert first == json.loads((HERE / 'first.json').read_text())
PY
```
