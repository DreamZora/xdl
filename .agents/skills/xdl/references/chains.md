# 从显式步骤生成和核对一条流路径

用 `wiring plan` 列出已选步骤、接线来源和各段状态成本；选择 `chain` 时不会自行插入流水或换钟。例如下列 `path.json` 先切断反压，再接两级弹性流水：

```json
{
  "top": "relay",
  "chain": {
    "width": 8, "clock": "clk", "reset": "rst", "max_state": 27,
    "steps": [
      {"name": "spill", "component": "std.stream.cut",
       "params": {"MODE": 2}, "max_state": 9},
      {"name": "delay", "component": "std.stream.pipeline",
       "params": {"N": 2}, "zero": {"stop": 2}, "max_state": 18}
    ]
  }
}
```

```sh
"$x" wiring plan path.json --library-root "$std"
"$x" wiring emit path.json chain --library-root "$std" > relay.xdl
"$x" wiring check path.json relay.xdl --library-root "$std"
```

只重定向到新文件。预期 27 位逻辑状态；把第一段上限改成 8，规划必须在 `relay.spill` 报错。修改生成文件中的 `MODE` 也要被原合同拒绝。实际交付、延迟和关键路径另验。

- 每个组件必须由显式库根提供。默认传 `T = uint[位宽]`，参数是宽度值时填 `"width_param": "W"`。`zero` 按给定宽度检查绑零输入。
- 在一个多路仲裁段上给 `lanes` 时，入口多出逐路 `last`，仲裁段给出即时 `grant`。其他步骤把尾标放在数据最高位一起传送，仲裁前的每一步按路复制，状态上限按整步合计。
- 两域时在换钟步骤写 `"crossing": true`，同时在 `chain` 给出独立 `output_clock` 和 `output_reset`。两侧均为上升沿、同步高复位，复位释放须由工程协调。声明不能证明同步电路正确。
