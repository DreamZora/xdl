# 第 77 阶段构建和测试矩阵

## 首次失败与修复

在完整干净副本 `ec38de31` 运行旧[重建脚本](../experiments/stage51/rebuild.sh)，关闭默认特性后，两个内嵌测试因语法错误退出。用同修订的 `cargo test -j 6 --locked --release --no-default-features --all-targets --no-fail-fast` 穷尽失败，得到 432 项通过、8 项失败、10 项按常规忽略，退出码 101。[失败记录](../experiments/stage77matrix/failures.json)按目标保留输入位置、诊断、测试名和原日志摘要。

| 目标 | 失败原因 | 如何继续核验 |
| --- | --- | --- |
| 两个[扩展合同测试](../src/extensions/contract.rs) | 关闭局部类型标注后，`let mixed: bit` 和 `let tap: uint[2]` 在冒号处报 E_SYNTAX | 两处改为按运算和入参推导宽度。原有 IR 依赖、悬空引用和错接流水断言均保留 |
| 五个[绑定测试](../tests/extension_binding.rs)和一个[会话测试](../tests/extension_session.rs) | 未绑定叶子 [Multiply](../examples/stage54bind/local/Multiply.xdl) 使用 `umul`，关闭全积后先在调用处报 E_CALL，未走到 F46 端口定位 | 关闭全积时要求原包明确拒绝。仅在临时副本使用[无符号部分积](../tests/fixtures/Multiply.xdl)，换入后再生成锁，继续运行原有绑定、双 RTL 和会话用例 |

修复 `a0d294a7` 只改测试和测试输入，未改生产逻辑、原包和历史档案。逐对比较所有 8 位无符号输入的乘积和样本顺序。这项替代限于完全已知输入，未以它推断含未知位的等价性。

## 覆盖条件

[重建脚本](../experiments/stage51/rebuild.sh)的 `eed0794f` 补上 `experimental-reset-budgets`，保留每项配置的完整日志并允许分组并发。[复核工具](../experiments/stage77matrix/__main__.py)从 Cargo 别名清单查漏，按测试名核对补测项，逐组对照本修订跟踪的 Python 模块、程序和实测数量。根目录下的层次性能探针执行两拍计数器自检，性能结论另查[第 74 阶段](roadmap.md#第-69-至-77-阶段)。存储向量和 MCU 端口事件先按原入口导出。时序、展开和仿真规模保护测试均须实际执行。

完整命令和依赖见[复测入口](../experiments/stage77matrix/README.md#复核)。使用仓库外完整副本或独立 `target` 子目录，保留同版工程包、内包和两个解包程序的摘要。CPU 并发执行期间只判定功能和覆盖。
