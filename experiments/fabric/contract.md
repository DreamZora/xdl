# 原生物理实现接口（候选）

[预登记](../through183/README.md#原生位流追加登记)的生产端仅接收电路、约束和显式器件数据。
数据目录只有 `device.json`（[Device](../../src/fabric/mod.rs)，schema=1）与 `switches.bin`。
`device.json` 必须用 `switches_sha256` 绑定本包开关文件的确切内容。设备包互换同尺寸但不同版本的文件也必须拒绝。工程的设备描述可在 `[config]` 固定 `part`、`package` 与 `fabric_sha256`（原始 `device.json` 的 SHA-256，小写十六进制），均须匹配。

`switches.bin` 是连续记录，无文件头：小端 u32 的 from, to, delay_flags, count，紧跟 count 个小端
u32 的 write。delay_flags 的最高位为逻辑反相标志，低 31 位为 delay_ps，端到端极性必须为正。线号从 0 起；同一金属导体只有一个线号。双向开关列两个方向；没有隐含连接。
write = 2 × 全局位地址 + 目标值，位地址范围 [0,bits)。上电默认全零，ones 列置一地址；
选中的站点、参数及开关覆写默认值，显式写入相互矛盾时禁止生成。时延 0 表示无数据，不能用作达标依据。
站点不同模式分别列出，至少占一个资源号；共享资源的站点互斥。Site.name 唯一。
站点的 pins 包含可接的全部引脚，未使用的输入必须对功能无影响；不可悬空的常量由数据写入或逻辑显式驱动。
不允许包内指令、外部命令、设计输入或预实现路径。器件型号与封装均为非空字符串。

## 硬件语义

所有逻辑网络单驱动，含常量（用无输入全 0 / 全 1 的 LUT 输出）。标量用原名，多位从低位开始用 `a[0]`。
端口对应单独的 Cell，name 即该端口位。布线只使用 Cell 的实际引脚。种类、引脚名大小写固定：

| kind | 输入 | 输出 | params |
| --- | --- | --- | --- |
| input / clock | — | O | 空；按端口约束固定到同名 pad，clock 是时钟输入 |
| output | I | — | 空；按端口约束固定到同名 pad |
| lut | I0、I1…至实际元数 | O | 2^lut_inputs 个真值，I0 为索引最低位；少输入按高位重复 |
| dff | D、CLK | Q | 上升沿，无使能，复位及使能逻辑在前级；不含上电保证 |
| ram_old_256x16 | RCLK、WCLK、RE、WE、R0..7、W0..7、D0..15、N0..15 | Q0..15 | 4096 个初始化位，按字从低到高，每字低位先行 |
| ram_fall_256x16 | 同上；WCLK 下降沿 | Q0..15 | 先在上升沿读并锁存写事务，随后在下降沿写入 |
| ram_hold_2048x10 | CLK、EN、WE、A0..10、D0..9、M0..9 | Q0..9 | 同上，20480 位；EN 有效时 WE 选择写，否则读；写时输出保持，只接受读写互斥 |
| umul_8x8 | A0..7、B0..7 | Q0..15 | 组合无符号全积 |

RAM 逻辑操作均在同一上升沿接受，未读时保持，M 为高有效逐位写掩码，N 为低有效逐位写掩码；写优先、同步复位抑制及读结果复位由综合显式处理。
`ram_old` 只用于能保证同址读旧的器件。选 `ram_fall` 时，时钟从低电平开始，首次有效边沿必须为上升沿；第一次复位在该沿采样。该沿之后改变输入或复位都不能取消已经接受的写。若高电平停钟，物理写等待首次下降沿，必须在重新上升前完成；单列高电平半周期建立预算和未证时序弧。

同一站点多模式须通过不同 kind 区分。数据没有声明对应能力时禁止误用相邻模式。

- `synth::synthesize(design: &crate::ir::Design, device: &Device) -> Result<Circuit, String>`
- `pnr::place_route(circuit: &Circuit, device: &Device, graph: &Graph, pins: &PinMap, seed: u64) -> Result<Layout, String>`
- `encode::encode(bits: &[u8], recipe: &encode::Recipe) -> Result<Vec<u8>, String>`

约束文件为 JSON：`{"part":"…","package":"…","pins":{"clk":"21","q[0]":"…"}}`，pins 为 PinMap。
命令：`xumi implement FILE.xum|PROJECT.toml --device-data DIR --pins pins.json --seed 1 --out NEW_DIR`。
产物 `image.bit`、`circuit.json`、`layout.json`、`report.json`。文件名不代表镜像内部格式。
独立复查资源、连通性、路由冲突、单位置位与未选择开关。修改逻辑真值、引脚、独立掩码和时钟均须影响实际实现；
超容量、位地址越界、错封装、开关短接及缺边须失败且不留下可用的半份交付。

## 单字节和完整程序复验

- 极小图有两个输入、一个 LUT2 和一个输出。建立三条开关连接，真值写入高半字节，配置位 4、5、6 置一。异或得到 `6e`，改为与得到 `1e`。换错封装、删一条互连、试图覆盖旧目录均须拒绝。还原再用工程入口应得到原字节。该夹具只判定编译器管线。
- 从技能的[分频灯](../../.agents/skills/xumi/references/implement.md)提取实际引脚，在无脚本生产环境按 50 MHz → 2 Hz 生成 HX1K 配置。半周期 12,500,000 个上升沿需要 24 位计数，另有 1 位 LED 状态；按端口与 25 个物理寄存器核对，不当作时序或实板证明。
