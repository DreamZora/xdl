# 第 191 阶段：普通帧也能独立校验固定命令

2027-01-02 UTC · 验收基线 `3459f72b`。[原有逐记录校验](stage-191.md#校验按数据字还是按位平面计算)要求有配置来源，不能用来描述不含可变位的命令。普通帧选 `crc="modbus"`，校验实发的命令或载荷，不为协议中的常量分配配置地址。基线在编制器读取 `recipe.crc` 时不接受该值。

## 先固定线序与失败条件

- [CRC-16/MODBUS 参数与参考值](https://reveng.sourceforge.io/crc-catalogue/16.htm#crc.cat.crc-16-modbus)：初值 `ffff`，每字节低位先入，右移多项式 `a001`，不取反，低字节先发。ASCII `123456789` 得 `4b37`，实发 `37 4b`。将校验字继续送入同一寄存器后余数为零。不得沿用 X25 的末尾取反或 UMTS 的初值与字节序。
- [Mistral 665cb3c2 帧尾代码](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-files.cc#L189-L209)及 [SX120F 的 190 字节长度](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cvd-sx120f.cc#L50-L52)：`ec 64` 与 188 个零、`ae fb` 与 8 个零分别从初值开始，线序应为 `5d 01`、`60 44`。预期由每字节反转后按 `8005` 左移逐位计算，再反转 16 位结果得出，不使用生产查表。覆盖[上游格式变更](https://github.com/Ravenslofty/mistral/commit/e48ce11bcd1007083f41db9cf1e5d0040cc15a65)中的两段独立校验边界；不把压缩对齐当成原始命令的一部分。
- 使用[具名八位器件](../experiments/stage184/description/device.toml)改配方。首帧取非零配置 `6e`，校验应为 `3e ac`。后接两段固定命令；篡改任一段的内容、移除末字节、调换校验字序应拒绝读回；撤回后再从完整镜像取回每个配置位。
- 连续校验把九个 ASCII 字节拆成三帧，只在第三帧发送校验，第四帧复位。改首帧一位，第二帧应复用字节并推进寄存器，第三帧重算校验，第四帧保持。撤回后必须恢复原字节。保留[逐记录原例](../tests/fabric_word_checks.rs)以独立按位计算检查 `bank.record_checks.crc16_modbus`，它仍只按记录重置，不使用普通帧的累计状态。

按[上游失效判据](studies/pir-regressions.md)核对真实字节和坏稿，不能从读取成功推出芯片可运行。[Mistral #17](https://github.com/Ravenslofty/mistral/issues/17)报告的是另一型号上的加载问题；这一组只验证传输格式，不是该问题的修复或硅片验证。
