# 要求一个指定的物理接口

用 `xumi device check DIR` 先检查[具名器件](device-description.md)。在工程的引脚文件中把器件接口的每个端口指向一个实际顶层信号位。例如：

```json
{
  "part":"harbor", "package":"eleven",
  "pins":{"clk":"CP","rst_n":"R","d":"P","q":"Q"},
  "interfaces":{"modes":{
    "serial":{"reference":"clk","clear":"rst_n","data":"d","out":"q"}
  }},
  "clock_plan":{"releases":{"rst_n":{"clock":"clk","rising":true,"min_ps":50,"max_ps":100}}}
}
```

配合示例中的 `sample.xum` 与 `device.toml`，在输入目录运行：

```sh
xumi implement sample.xum --device-data . --pins serial.json --out capture
```

示例的时钟 CP 和数据 P 各占一对脚，复位低有效。预期 `capture/image.bit` 为 `45 0a`。如果板上负脚 N 另有用途，在 `interfaces` 中增加 `"reserved":["N"]`，该模式应被拒绝。不要把负脚再当一个独立数字端口。

用 `report.json` 的 `device_bindings.interface_bindings` 核对选中模式，再按 `interfaces.modes` 对照实体和专线。若资料缺失，查 `interfaces.blocked` 给出的原因。硬绑定不能换成同延迟普通寄存器。确认应用的复位、建链条件和就绪延迟与模式一致；[生成镜像](implement.md)后仍要独立解码和回放。
