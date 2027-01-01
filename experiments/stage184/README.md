# 第 184 阶段：物理实现入口的预登记

起点 [f2976c1e](https://github.com/DreamZora/xumi/tree/f2976c1e3f6f32b6db91119f777f2a2f0891092a5832df428eb4f3a1aabbf91c)。本轮使用 [PIR 分层职责](../../docs/architecture.md#分层物理实现-ir)和[上游风险清单](../../docs/studies/pir-regressions.md)，不以报告字段代替物理验收。

1. 先从现有 [单字节夹具](../../tests/implement.rs)的真值和三条开关独立计算。两个输入依次为真值地址最低和次低位，异或真值 0110、与真值 0001，配置低四位应为 1110。依次走直接文件、清单、还原文件，完整输出必须是 6e、1e、6e；预先存在的输出不覆盖。读入阶段先拒绝位别名、错封装和过期的开关内容。
2. 在同一份原问题上分别给出正常方案和篡改方案。设两个反相开关串联；删掉一段、再启用第三个输入到接收线的默认开关、互换引脚、重复占用、漏掉一个必需站点或硬约束，逐项独立拒绝，恢复后通过。以[未选支路也会短接](../../tests/fabric_configuration.rs)为起点，检查器直接看原器件和引脚，不信任求解器自己宣告的合法性。没有通过检查的解不能进入编码。缺时序模型不签核。
3. 在第一次引入新描述前登记具名单元、端口顺序、局部逻辑和独立读回题。器件与板分开，改名和同名改行为分别复测；必须拒绝未知必需能力、结构环、越界、损坏的锁和未被消费的配置字段。保持 schema 1 输入、原输出文件、失败顺序和显式接入。导出内部结构不能成为必经的中间文件。
4. 用[四个旧包](../../.github/targets/README.md)在无 EDA 环境重新生成并独立解码。GateMate 掩码 RAM 全零帧不能省，UP5K 读回按原证据区分时钟沿。与 185 联验时加换档、撤回，186 另查加载和复查开销。EG4/YADAN 走[独立目标](../../docs/studies/fabric-eg4-yadan.md)，不能替换两族回归。

在 GitHub Actions 的 CI 手动运行中选 `validation=pir`，最小测试包含 `cargo test --locked --test implement --test fabric_configuration`。实器件另选 `validation=targets` 和 `target_scope=native`、`183`，后者只使用已开放的 183 题。解包程序与端到端测量分开记录。实际保留工程及修改题在冻结后才开放。
