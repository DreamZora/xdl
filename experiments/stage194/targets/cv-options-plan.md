# 194 · 让 SX120F 的全长未压缩观察件能由另一实现读回

2027-01-02 UTC · 基线 `3459f72b`。原 [PRAM 与 CRAM 联合交付](cv-periphery-plan.md)缺 1,020 字节选项区和 616 字节尾部，不能直接用外部读者加载。这一轮保持同一张图、同一组选择器和同一个 `5CSEBA6U23I7` FPGA 观察范围，单个 Xumi 将完整传输直接写入 `image.bit`，不以空芯片镜像、参考区段或已编译的工程补足头尾。独立读回和错误检查在另一进程完成。**不用于下载**：保留片内未建模区留白、驱动极性和时序未知、未验证上电与真实封装通路的限制。

## 写入位置和未压缩长度

- [型号](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/models.txt)选 `se120b` 的 SX120F，标识为 `0x2d02`。按[裸片选项](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cvd-sx120f.cc#L39-L55)、[清零与缺省](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-opt.cc#L151-L178)、[位表](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/opt-mux.txt)和[按字段宽度写入](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-bmux.cc#L271-L309)处理。第 6 条带 19…26 仅有八位，记录低八位 `02`，不是完整器件指纹。第 6 条带 35 是 `COMPRESSION_DIS`，未压缩时为 1。按 [Mistral 编译入口](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/mistral-cv/main.cc#L619-L711)在默认选项上显式设置这一位；不从用户电路推断未声明选项。
- [传输布局](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-files.cc#L267-L295)从 128 个 `ff` 和四个 `6a` 开始。32 条带 × 40 位，坐标 (s,b) 对应字节 `132 + 4b + s//8` 的第 `7−s%8` 位。ORAM 后两字节零，字节 294…295 为从 132 起的 162 字节 CRC16/MODBUS（低字节先出），再填 724 个 `ff`。Xumi 的原 PRAM、CRAM 位址保持不变；附加的 1,280 位从 53,851,552 开始，按传输先后和字节内低位在前编号。所有位都要求 `sent=true`。
- 全长 `1,020 + 43×916 + 7,605×916 + (190+2) + (10+2) + 412 = 7,007,204` 字节。未压缩长度字段为 `7,007,204×8−2,437 = 56,055,195`，低 25 位写在条带 5 的位 15…39，高 7 位写在条带 4 的位 0…6。不能套用压缩调整常量 2,853，也不能仅用帧区长度。这里是固定几何参数，不向量内猜测可变长度。
- [末尾两段](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-files.cc#L205-L228)分别是 `ec 64` 补零至 190 字节和 `ae fb` 补零至 10 字节，各自重置并按普通帧计算 CRC16/MODBUS，最后填 412 个 `ff`。原编制器只允许在地址银行的单条记录内使用此校验，普通帧需要通用 `recipe.crc = "modbus"`。不得硬写校验字或把固定标记当作可变单元。

## 独立检查与恢复

1. 对同一编制包运行外围原稿、共用 V11、改水平时钟、改西侧数据、空闲时钟对、ALM 的 KEY=9、25 和恢复原稿。真实交付的 7,005,568 字节中段按同次实测对照，区域、长度、状态及原始输入同修订。选择 V11 时改 PRAM 字节 38,788，在全长文件中应为 39,808；改水平选择时 PRAM 不变；KEY 改动只触及两列及各自校验。另给一份只改 JTAG 用户值的合法配置，编码首尾字段以外不得变，撤回后恢复。不得用 `cycle` 工具生成需送给 Xumi 的参考外围。
2. 运行锁定的 [mistral-cv cycle](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/mistral-cv/main.cc#L77-L98) 重新加载各个已判明长度和模式的文件，保存结果须逐字节一致。用同版 `comp` 从独立空设计、显式选项取得 ORAM 及尾部对照；只比这两处，不使用该工具生成的逻辑或路由数据。分别从新文件恢复实际 PRAM 选择、CRAM 核心或逻辑变位。空白部分另计，不能由格式互操作推断其他开关或可启动。
3. [上游修正](https://github.com/Ravenslofty/mistral/commit/e48ce11bcd1007083f41db9cf1e5d0040cc15a65)涉及尾部和长度，[读取器](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-files.cc#L44-L117)加载图并非完整的校验器。独立检查并用原生读回拒绝损坏的标记、填充、间隔、三处校验、末字节截短。错误长度、料号和压缩标志重算校验后，原生格式读取只报告实际位；必须由独立字段检查拒绝，不能把坏长度或压缩数据交给不检查长度的外部读者。向 Xumi 交旧的纯中段、漏掉一位的描述和断路条件，均须拒绝；随后恢复。参照[配置字段失效规则](../../../docs/studies/pir-regressions.md)与 [Mistral #17](https://github.com/Ravenslofty/mistral/issues/17)，不得将这些结果计作厂商数据、完整设备迁移或实板通过。

手动 Actions `validation=pir`，在 `cv_periphery` 同修订验收之后运行 `bash experiments/stage194/targets/cv-options/check.sh target/release/xumi "$RUNNER_TEMP/hardware/cv-options" "$RUNNER_TEMP/mistral"`。需 CMake、Ninja、C++、liblzma-dev、Git 及已有物理验收环境。
