# 不经过外部综合和布局布线，直接生成配置镜像

用 `xumi device check DIR` 检查器件数据。要查某一位由谁写、某个站点为何落选，用 [`device inspect`](device-inspect.md)。目录可提供[具名描述](device-description.md) `device.toml`、[可搬移包](device-pack.md)或原 `device.json` 加 `switches.bin`，不能混用。工程设备的 `[config]` 用 `fabric_sha256` 固定原声明身份。引脚由工程指定。以下约束仅用于数字核验，**不是开发板引脚建议**。

要在完整时序约束和模型下比较实际硬件，使用[九档选择](profile.md)。在 `report.json` 看实际获选、备选和失效路径；没有合格方案时修改约束错误或器件数据后重试，不用删检查的办法取得成功。诊断表地址或局部资源冲突见[逻辑映射](logic-mapping.md)和[共享路由](shared-routing.md)。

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
- 具名器件用接脚文件顶层的 [`disabled_switches`](routing.md) 禁用指定开关。不要删除器件图上的边，或把配置位值写到接脚文件中。
- `timing=not_verified` 表示未签核，不能用种子、开关代价或生成成功推断频率。查看 `timing_analysis.coverage` 的 `negative_slack`、`missing_arcs`、`missing_routes` 和 `unconstrained`。按 `paths` 回查实际开关和单元，跨域、缺弧、保持时间与时钟偏斜要分开判定。镜像要另行解码并逐沿核对；原生生产不会执行这些验证。参阅 [GateMate 计数器与掩码 RAM](gatemate.md)及[独立外部对照](physical.md)。

看 `resources` 中的 RAM 模式。`ram_fall` 用于同址冲突没有读旧保证、但有独立反沿写口的器件。时钟初始为低，先给上升复位沿。正沿采样一次写请求后，地址、数据、使能和掩码由寄存器保持到下降沿。复位不能取消已接受的写；检查高电平半周期而不是整周期。旧 iCE40 试验数据请换用 `icestorm-20250207-xumi-2`。

若时序表把一个实测延迟分成相邻的两段，`timing_analysis.routes[].covered` 指出结构段与同一路径上实际计时的开关。没有有效归属的段仍在 `missing`，不可直接补零。比较两次时序报告前先核对数据包修订、布线和镜像。

## 从镜像区分写零和省略

```sh
"$x" device inspect "$DATA_ROOT/hx1k-tq144" --image blink-build/image.bit --bit 0
```

`matches[0].sent=true` 表示首位已传输，取值另看 `value`。读[条件帧组](../../../../docs/stage-196-inspect.md#多个坐标共用同一条指令)时，未发送或被裁去的零应为 `sent=false`。先查器件修订、命令和坐标；同一坐标可多次出现，整组都要匹配。预算耗尽不能当作镜像有多个解。

## 改动后在哪里核对

- 只改组合真值或换接收端：用[常驻实现和检查点](physical-edits.md)，看实际重用的站点和开关；比较[整网与支路重布](routing.md)时固定输入和种子。
- 核对[时钟和多角预算](routed-timing.md)、[异步断言和同步释放](fabric-reset.md)、[分银行存储](fabric-storage.md)、[乘积与预加](fabric-products.md)、[封装与专用接口](fabric-interfaces.md)。不要把模型缺项折算为零延迟。
- 对照[寄存表与进位](logic-ice.md)、[表树模式](logic-gm.md)和[帧编码](fabric-encoding.md)。先核对交付字节，不能只数综合后的单元。
