# 不经过外部综合和布局布线，直接生成配置镜像

需要的是器件数据目录，不是工具链或一个厂商程序。目录内的 `device.json` 描述资源、模式和帧格式，`switches.bin` 给出互连。不要混用不同包的文件。工程设备声明的 `[config]` 可用 `fabric_sha256` 固定 `device.json` 身份；它同时绑定开关文件。引脚由工程指定，不能只给器件名推断板卡接线。以下是数字核验的示例，**不是开发板引脚建议**。

在技能根目录，把下列约束保存为 `counter.pins.json`：

```json
{"part":"hx1k","package":"tq144","pins":{
  "clk":"21","rst":"112","led":"74"
}}
```

```sh
"$x" implement assets/blink/blink.xum --timing assets/blink/board.xumt \
  --device-data "$DATA_ROOT/hx1k-tq144" --pins counter.pins.json --seed 1 --out blink-build
```

- `--out` 必须是新目录。核对 `report.json` 的 `implementation=native`、引脚、资源、约束和数据修订。50 MHz、2 Hz 时，计数器为 24 位，另有一位灯状态。用 `circuit.json` 查驱动，`layout.json` 查每个单元的物理位置和开关。交付的镜像是 `image.bit`。
- 文件入口可用 `--lib`、`--image`、`-P`。清单入口用 `xumi implement xumi.toml --config NAME` 加相同的器件和输出选项；不要另传清单已定义的设计输入。需要核对测试时，先运行同配置的 [project --summary](project.md)。
- 标量引脚用端口名，向量逐位写如 `"q[0]":"74"`。时钟须选择目标支持的时钟脚。不能用常量代替未知初值，或为适配硬块改变复位、读写冲突和延迟。错封装、缺脚、拥塞和缺能力应修正输入或数据，不调用外部工具兜底。
- `timing=not_verified` 表示未签核，不能用种子、开关代价或生成成功推断频率。查看 `timing_analysis.coverage` 的 `negative_slack`、`missing_arcs`、`missing_routes` 和 `unconstrained`。按 `paths` 回查实际开关和单元，跨域、缺弧、保持时间与时钟偏斜要分开判定。镜像要另行解码并逐沿核对；原生生产不会执行这些验证。参阅 [GateMate 计数器与掩码 RAM](gatemate.md)及[独立外部对照](physical.md)。

看 `resources` 中的 RAM 模式。`ram_fall` 用于同址冲突没有读旧保证、但有独立反沿写口的器件。时钟初始为低，先给上升复位沿。正沿采样一次写请求后，地址、数据、使能和掩码由寄存器保持到下降沿。复位不能取消已接受的写；检查高电平半周期而不是整周期。旧 iCE40 试验数据请换用 `icestorm-20250207-xumi-2`。

若时序表把一个实测延迟分成相邻的两段，`timing_analysis.routes[].covered` 指出结构段与同一路径上实际计时的开关。没有有效归属的段仍在 `missing`，不可直接补零。比较两次时序报告前先核对数据包修订、布线和镜像。
