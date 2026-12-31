# 用独立模型回放映射后的乘法器

[两级流水](../stage59/Product.xum)默认是无符号 8×8。把乘法映射到 iCE40
UP5K，保留 DSP 外的中间寄存器。先审阅[扩展任务](../../extensions/ice40/product_native/package.toml)，
再从仓库根运行。需要 Yosys、ABC 和 Icarus Verilog；`XUMI_ICE_ROOT`
指向含 `share/yosys/ice40/cells_sim.v` 的安装根，模型版本由[回放合同](product.json)校验。

```sh
out=$(mktemp -d)
pkg=extensions/ice40/product_native
xumi extensions --extension "$pkg" --write-lock "$out/product.lock"
xumi extensions --extension "$pkg" --locked "$out/product.lock" --trust \
  --run ice40.product:external --input source=examples/stage59/Product.xum \
  --tool "yosys=$(command -v yosys)" --tool "abc=$(command -v yosys-abc)" \
  --out "$out/pipe"
xumi replay examples/stage60/product.json --netlist "$out/pipe/map/mapped.json" \
  --vectors examples/stage60/short.jsonl --model-root "$XUMI_ICE_ROOT/share/yosys/ice40" \
  --yosys "$(command -v yosys)" --iverilog "$(command -v iverilog)" --vvp "$(command -v vvp)"
```

预期 1 个 `SB_MAC16`、32 个 `SB_DFF` 和 32 个 `SB_DFFSR`。首行建立初始时钟，
后 21 个事件核对输出，第 8 个上升沿交付跨复位保留的 21。
合同检查资源和功能，未声明引脚直连或布线时序要求。
