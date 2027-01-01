# 同宽不代表布局相同

- [读出二维采样帧](../../../examples/sampling/typed/README.md)：输入接口直接传递有符号数组和行列坐标。使用原来的九拍输入。
- [接收命令并返回决定](queue/README.md)：正向载荷按 `T` 例化，反向回执内含枚举。带十二拍输入和可独立运行的原位串版。

这两项工程用单个开发版 `xumi` 执行，调用命令见各自的 README。需要硬件输出时，将 `--sim 文件` 换为 `--emit sv`、`--emit v`、`--emit rtlil` 或 `--emit gates`。各自的激励和 Xumi 文件已随工程提供。只验证一个接口是否匹配，用 `--emit signature` 即可。

## 开发机复测

以下命令复测更名前的历史结果。请先用 `git worktree add --detach .worktrees/replay/125-public-7eaade15 7eaade15` 检出迁移前的脚本与输入，在该独立目录中按原修订执行。

基线 `cf147b92` 与候选 `a1d354ef` 各用默认 release；另从候选建立[静态 ORC](../../../docs/stage-7d3.md#静态单文件构建)。按下列方式保留这三个文件，`old`、`candidate` 和 `jit` 均为可执行程序路径。开发机外部核对使用 Python 3.11+、Yosys、Icarus 和 vvp。

```sh
set -eu
out=$(mktemp -d)
for rev in cf147b92 a1d354ef; do
    mkdir "$out/$rev"
    git archive "$rev" Cargo.toml Cargo.lock build.rs src examples | tar -x -C "$out/$rev"
    cargo build --locked --release --manifest-path "$out/$rev/Cargo.toml" --bin xdl
done
old="$out/cf147b92/target/release/xdl"
candidate="$out/a1d354ef/target/release/xdl"
LLVM_CONFIG=llvm-config-21 RUSTFLAGS='-C target-feature=+crt-static' \
  CARGO_PROFILE_RELEASE_STRIP=symbols cargo build --locked --release --features llvm-orc \
  --target x86_64-unknown-linux-gnu --manifest-path "$out/a1d354ef/Cargo.toml" --bin xdl
jit="$out/a1d354ef/target/x86_64-unknown-linux-gnu/release/xdl"
python3 -m experiments.stage125.public "$old" "$candidate" --jit "$jit" >"$out/run.json"
cmp experiments/stage125/public/results.json "$out/run.json"
```

[复测程序](__main__.py)分别从[独立坐标和队列预期](../../engineering/sampling.py)及[命令收支](queue/__init__.py)核对行为，不把原电路的输出当成参考。省略 `--jit` 只运行解释、编辑和硬件验证，报告不含 ORC 数据，不应与含 ORC 的完整记录直接比较。详见[验收结果](../../../docs/stage-125-public.md)。
