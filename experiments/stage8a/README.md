# 8a　直接网表验收合同

两种输出都从同一份已检查的 Rust 硬件图生成。编译器不启动 Yosys、外部仿真器，也不生成中间 Verilog。外部工具只在交付之后用于回读、等价、独立重放和统计。

| 入口 | 必须保留的证据 |
| --- | --- |
| `--emit rtlil` | 无符号位宽、算术操作、选择器、时钟与复位极性、状态和用户模块边界 |
| `--emit gates` | 限于单比特 AND、OR、XOR、NOT、MUX、触发器、锁存器和用户实例。位选择与拼接直接接线。禁止残留字级运算 |
| `--emit netmap` | 复用双 RTL 映射的来源、特化、约束和路径，增加两种直出文件摘要、声明、实例、引脚、驱动和生成对象。关掉注释后仍可核查，旧文件、旧源码或旧约束须报错 |

## 判定

- [小电路清单](../syntax/suite.py)使用 `next` 的 36 组和独立激励，按[既有规则](../../docs/compiler-evaluation.md#第四阶段输出规划)检查映射前后等价。组合用 SAT，时序使用复位基例与归纳，故意接错的仲裁输出须失败。多钟重放不计为形式证明。
- [时钟](../../docs/clocking.md)检查边沿、锁存、同步和异步复位、释放链与跨域电平。拒绝行为双沿输出。通过原始单元和位序检查确认 `ASYNC_REG` 仍在。
- [追溯夹具](../rtl_map/README.md)区分合并、删除和未跟踪。关闭注释、改参数、换位置或错接后再恢复，比较热构建和干净构建。
- [R6a.2](../../docs/stage-r6a2.md)沿用两组地址、中断和轮询四种组合的原始源码、ELF、观察点、向量和 RAM 预期。两种 RTL 和两份直接网表分别回读与重放，错误不能被末态掩盖。单列生成耗时、文件大小、通用逻辑与外部工具成本。
- 8a 限于当前硬件图。系统边界外仍由测试环境驱动 ROM 和 RAM。存储端口、异步 FIFO、器件映射与物理时序另行验收。

## 从仓库根复测

需要 Python 3.10+、Icarus、Yosys。整机与 RV32 部件还使用 Linux、GNU time 和支持 RV32I 的 Clang、LLD、LLVM 二进制工具，固件复测环境见[系统说明](SYSTEM.md#从仓库根复测)。短测见[小电路](SMALL.md#从仓库根复测)。以下命令生成[验收报告](../../docs/stage-8a.md)对应的九份记录。

```sh
cargo build --release --locked
cargo test --locked --test direct_netlists --test map_cli
python3 -m unittest discover -s experiments/stage8a -t .
python3 -m experiments.stage8a.small --compiler target/release/xumi --json target/stage8a-small.json
python3 -m experiments.stage8a.clocks --compiler target/release/xumi --json target/stage8a-clocks.json
python3 -m experiments.stage8a.parts --compiler target/release/xumi --json target/stage8a-parts.json
python3 -m experiments.stage8a.tracking --compiler target/release/xumi --json target/stage8a-tracking.json
python3 -m experiments.stage8a.scale --compiler target/release/xumi --json target/stage8a-scale.json
python3 -m experiments.stage8a.system --compiler target/release/xumi --json target/stage8a-system.json --cost target/stage8a-system-cost.json
python3 -m experiments.stage8a.system_fsm --compiler target/release/xumi --json target/stage8a-system-fsm.json
python3 -m experiments.stage8a.exports --compiler target/release/xumi --system target/stage8a-system.json --json target/stage8a-exports.json
```

- [小电路](SMALL.md)检查组合 SAT、时序基例和归纳以及故障检出。[时钟与层次](CLOCKS.md)核对专用状态单元和边沿。[优化追溯](TRACKING.md)核查逐位来源及十次工程快照。
- [部件](parts.py)逐个隔离 RV32 的五个部件、AXI 桥和中断核。中断核先检查 767 拍在途访问和中断，再把三根中断输入拉低，复用 R6a.1 的 8,018 拍程序，要求新增 CSR 和中断标记保持零。整机见[四种输出对照](SYSTEM.md)，独立千实例集中器见[规模检查](SCALE.md)。
- [导出测量](exports.py)读取本机本次完整系统报告，要求编译器和产物摘要与已回放的字节一致。每种格式先在常驻会话预热一次，再各测八轮，每轮先冷导出再读常驻响应。轮换顺序后逆序再轮换。冷进程计入 GNU time、进程启动和管道传输，常驻请求计入输入读取、编译器的缓存访问、JSON 编码、管道传输和 Python 解码。两者均在计时后核对摘要。
