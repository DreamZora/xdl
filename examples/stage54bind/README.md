# 从逻辑端口到器件引脚

从仓库根运行。`project` 用清单指定的扩展加载 Xumi 模型；`bind --verify` 才会调用外部工具，检查绑定后两种 RTL 的引脚行为。

```sh
x=target/release/xumi
d=examples/stage54bind
"$x" project "$d/xumi.toml"
"$x" wiring check "$d/lanes.json" "$d/Bank.xum" --library local.cells.logic="$d/local/Logic.xum"
"$x" project examples/stage54local/xumi.toml
"$x" project examples/stage54other/xumi.toml
"$x" project examples/stage58/xumi.toml --matrix --events
```

- [Bank](Bank.xum) 的左右通道同宽。把左路的 `data = d_l` 改接 `d_r`，类型仍正确，[接线合同](lanes.json)会在 `Bank.left.data` 报错。乘法保留普通 Xumi 实现。
- [Braid](../stage54local/loom/Interleave.xum) 将两个输入按位交错，`swap` 交换奇偶位；[StatusMux](../stage54other/StatusMux.xum) 对四个选择位置逐一检查选中位与其余三位相反时的输出。
- [流水矩阵](../stage58/xumi.toml)驱动真实高低电平。上升沿两级流水在暂停时同时保持数据与标签；下降沿三级流水在低有效复位后输出 `2`。

## 用 Icarus 验证可信的数字模型

```sh
out=$(mktemp -d)
bind_leaf() {
    "$x" bind --verify --iverilog "$(command -v iverilog)" --vvp "$(command -v vvp)" "$@"
}
bind_leaf "$d/Bank.xum" --extension "$d/local" --device lab --out "$out/lab"
bind_leaf examples/stage54local/Braid.xum --extension examples/stage54local/loom \
    --device loom4 --out "$out/loom"
for top in Tagged Falling; do
    bind_leaf "examples/stage58/$top.xum" --extension examples/stage58/local \
        --device lab --out "$out/$top"
done
```

外部模型须匹配[寄存器包](../../extensions/ice40/register/package.toml)和[查找表包](../../extensions/xilinx/xc7/package.toml)指定的版本。将 `cells` 设为本机 Yosys 数据目录。切换到 iCE40 时，寄存器使能脚接 `enable | rst`，才能在禁止写入时同步清零。

```sh
cells=/usr/share/yosys
bind_leaf "$d/Bank.xum" --extension "$d/local" --extension extensions/ice40/register \
    --device ice40 --model ice40.register.reg="$cells/ice40/cells_sim.v" \
    --model ice40.register.gate="$cells/ice40/cells_sim.v" --out "$out/ice"
bind_leaf examples/stage54other/StatusMux.xum --extension extensions/xilinx/xc7 \
    --device xc7 --model xilinx.xc7.mux="$cells/xilinx/cells_sim.v" --out "$out/xc7"
```
