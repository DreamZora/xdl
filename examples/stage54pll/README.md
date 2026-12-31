# 先查两端逻辑，再接入倍频模型

从仓库根运行。两份清单分别独立核对源端、接收端，未接入外部时钟模型。

```sh
x=target/release/xumi
"$x" project examples/stage9b/xumi.toml --matrix
"$x" project examples/stage54pll/xumi.toml --matrix
```

审阅并信任[任务与模型](../../extensions/lab/pll_native/package.toml)后，用 Icarus 和 OpenSTA 核对派生钟、停钟失锁与重新锁定：

```sh
out=$(mktemp -d)
for case in project double; do
    "$x" extensions --extension extensions/lab/pll_native --run lab.pll:verify \
        --input project="examples/stage54pll/$case.toml" --out "$out/$case" \
        --tool iverilog="$(command -v iverilog)" --tool vvp="$(command -v vvp)" \
        --tool sta="$(command -v sta)" --trust
done
```

查看各输出目录下的 `results.json`。[50 → 200 MHz](project.toml) 核对 28 次接收器采样；[40 → 80 MHz](double.toml) 核对 14 次两级延迟输出。OpenSTA 回读时钟和端点，不检查数据路径裕量。
