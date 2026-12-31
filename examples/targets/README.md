# 同一电路，两个速度等级

[demo](demo.xum) 的 `fast` 经过一个缓冲器，`slow` 经过两个。先在仓库根检查两种输入和[传递依赖锁](xumi.lock)：

```sh
d=examples/targets
xumi project "$d/xumi.toml" --locked
xumi wiring check "$d/chain.json" "$d/demo.xum" --lib "$d/Buffer.xum"
```

把第二级的 `data = a.y` 换成 `data = x`，两个输出仍与输入相同，仿真会通过。[接线检查](chain.json)能在 `demo.b.data` 指出旁路。

工程默认选择[慢档](slow.toml)；换为[快档](fast.toml)后需重新验锁。要比较两档延迟，用 Yosys 将两个实例逐个换成 [BUF](buffer_map.v)，把同一张网表分别交给 OpenSTA：

```sh
out=$(mktemp -d)
xumi project "$d/xumi.toml" --locked --emit v > "$out/logic.v"
yosys -qp "read_verilog $out/logic.v; techmap -map $d/buffer_map.v; select -assert-count 2 demo/t:BUF; select demo; write_verilog -selected -noattr $out/mapped.v"
for view in slow fast; do
    VIEW="$d/$view.lib" NETLIST="$out/mapped.v" sta -no_init -no_splash -exit "$d/paths.tcl"
done
```

[周期 5 ns，输入、输出各占 1 ns](paths.tcl)，路径可用 3 ns。

| 演示库 | 单级延迟 | fast 裕量 | slow 裕量 |
| --- | ---: | ---: | ---: |
| [慢档](slow.lib) | 2 ns | +1 ns | **−1 ns** |
| [快档](fast.lib) | 1 ns | +2 ns | +1 ns |

慢档的负裕量是预期结果。这里用的是教学用标量延迟，不代表实际器件。
