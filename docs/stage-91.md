# 第 91 阶段　语言完整性与标准库现状

## 结论

**1.0.1 能表达这次抽取的电路。已复现的主要障碍是跨文件声明需要重复、同宽错接能够通过类型检查，以及把验证点误用为标准库位宽限制。** 第三项已在主分支[修正并复测](stage-91-parameters.md)，另两项已有明确反例和现行写法。以下以发布版作为可复现的初始状态，开发版改动另列。

| 问题 | 已核查的结果 | 写工程时如何使用 |
| --- | --- | --- |
| 哪套语法可以交付 | [原始三组语法](../experiments/stage91/baseline.json)共 42 份文件。14 份 next 全部生成 IR，两份程序各重放 36 种参数、3,746 次沿后或组合检查，其中 1,146 次另核沿前。clocked 为 8 个 E_SYNTAX、6 个 E_CONST，step 为 14 个 E_SYNTAX | 用 [next](syntax.md)。另两套仅作首轮对照，不能直接交给 Rust 程序 |
| 数据与参数展开 | [组合试验](stage-91-types.md)覆盖记录、枚举、局部函数、静态生成、进位、全积、移位。每份程序 1,512 组输入在七路结果一致，23 项受控拒绝 | 动态取位用 `bit_at(shr(a,k),0)`，已知越界取零。函数返回记录先绑定再取字段。补码乘积仍是 uint，456 个负数位型直接与 0 作大于比较都会得到真 |
| 多文件与复用 | [三层双库根](stage-91-composition.md)能做传递导入、参数特化和逐字段双向接线。17 次拒绝后都恢复。镜像支路的 ready 错接同宽 valid 能编译，第 3 拍应为 13 却变为 10 | 库公开模块，类型、接口、函数仍局部。核对声明顺序、两端布局、每条使能来源与停顿行为。签名正确不足以判定电路正确 |
| 状态与执行引擎 | [时钟、复位、跨域和存储](stage-91-state.md)的 17 组电路均通过显式事件，隐式解释 7 组、选装 ORC 2 组可执行。66 份外部回放的 1,000 个观测点一致 | 单寄存器双沿更新限行为仿真。同钟不同寄存器分用两沿可四路输出。逐位未知与多域使用显式事件，约束检查与实际 STA 分开 |
| 标准库到底有多少 | [正式库](../stdlib/README.md) 2 个键、3 个组件。按[目录和别名](stage-91-library.md)归并，实验库 45 个逻辑组件，含 3 个同名旧实现。每份程序对 63 个导入位置核对 32,525 条引脚样本或事件，包含别名 | 用显式根并检查真实来源。混传正式根和实验根时，45 个分组调用中有 40 个不会撞键，不能依靠重名错误防止误用。未把这 40 个当成正式支持 |
| 哪些重复电路可抽取 | [97 个公开文件与 6 个边界](stage-91-projects.md)显示局部函数可以保留 FFT 的通用单元数。UART 换用试用队列虽符合所测行为，调用层仍多 11 个单元、3 个触发器。RLE 的队列和试用实现同源 | 舍入与限幅可独立复用，舍入位置、保留进位、队列深度和存储实现仍由工程决定。不能把同源替换算作独立证据 |
| 同一接口能否直接互换 | [两个位宽、三个缓冲级](stage-91-flow.md)共 48 次综合网表回放。W=8 时 XStored、XSkid 各用 9 位状态，首笔交付分别在第 3、2 拍。XCutReady 用 18 位，连续停顿时可多接收一笔 | 标明容量、首拍、满时替换、无效载荷、复位以及组合路径。明确选择是否使用[停顿保持检查](../xumi_tools/observe/temporal.py) |

[外部项目对照](studies/completeness-91.md)列出 Veryl、Chisel、SpinalHDL、Amaranth 和 OpenTitan 如何分别处理名字、位宽、方向、握手和容量。比较用于选取反例，未做跨项目性能排名。

## 本轮已处理

- 修正[动态选位](syntax.md#静态生成和索引)的错误说明，补上[函数返回字段](syntax.md#组合纯函数)的可行写法。保持原有硬件语义。
- [F63](language-feedback.md#f63-已验证参数不应限制可例化范围) 将三个正式组件的可用范围和验证覆盖分开。现可传任意正 W 给 XStored，任意正 W、E 给 XExtend，任意 1 ≤ N ≤ W 给 XNarrow。保留默认值，超出原 20 点时提示。复测含 102 组窄化二态证明和 37 组逐位与成本比较，两组证据不相加。原来被拒绝的 26→8 在[真实调用](../experiments/stage91/widths/conv.py)中保持功能，调用层减少 57 个通用单元。
- [通用属性](stage-91-parameters.md)也供工程自定义库使用。缓存命中、调用方改名、V1 回放、错误后的恢复、编辑器和工程依赖均有检查。已发布版本与历史结果保持不变。

## 建议的下一步

1. **第 92 阶段先复核值得收录的库组件。** 先查 XRoundEven 与正式窄化的原宽和加一位组合，再查 XMaskMerge 和 XDelay。逐一对照负半值、进位、未知掩码、末级保持和复位。每项都要给调用者级的成本与等价证据。无法保留观察点、发生无法解释的硬件回退或只有同源复用时，继续试用。
2. **并行解决接线和跨文件维护成本。** 用现有映射检查错接，比较保留显式接线、工具生成和共享声明三种方法。要求命中镜像错误、保留合法重排和显式例外、能在编辑恢复后指向当前源位置。若工具可以等价解决，不扩充核心。导出类型或函数须另验所有权、同名冲突和依赖失效。
3. **随后再在完整工程复核。** 把已通过的小模块接回多文件工程，检查业务结果、协议、停顿、重启与资源成本。不得以模块 SAT 证明代替系统回放，或用综合结果推断布线频率。扩展时序或存储覆盖时按[器件核验边界](stage-91-state.md#已有证据与再验证条件)验收。

## 审计范围

基线为 [1.0.1](1.0.1.md) 的冻结源码 `1957cad3`，审计开始于主分支 `79bb0874`。区分私有发行包内的静态程序、同源普通程序、源码附带的工具、显式选用的实验库及历史原型。发行程序 SHA-256 为 `a6eafa8abd91c293bc47568f4f3124fe3b624c3bc5cbc20b98e69a73cff69d34`，普通构建为 `454dab159d3d76253c7a7444b8c318a5f7cf928cb5bf94581619ed6130a6b12f`。可从[发行记录](../experiments/patch_release/build.json)复核。

本轮回答三个问题。目标电路能否表达、跨模块与跨工程能否复用、错误能否在交付前被定位。分别记录可接受的写法、可运行的替代写法、刻意拒绝、缺少证据和已复现的偏差。不给整门语言打完整度百分比。分母不能从语法条目数、其他语言的 API 数量或通过的测试数得到。

| 检查 | 最小证据 |
| --- | --- |
| 类型、位宽、运算和参数化 | 同一作用的合法、边界和拒绝实例，分别核对宽度、符号解释和首个错误 |
| 层次、接口和多文件复用 | 独立模块的声明、实际接线、同宽错接、可见性与跨文件身份 |
| 时钟、复位、存储和仿真 | 逐拍或逐事件的预期，切开能解析、能展开、能执行、能导出和有物理证据的范围 |
| 正式库和实验库 | 发行文件及根目录、导入键、公开组件、参数边界和跨工程代价，单列别名与私有依赖 |
| 真实使用与同接口替换 | 从公开工程定位重复表达。另选同引脚流控组件，在同一输入上比较反压、复位、交付拍和组合路径 |
| 外部参考 | 以原始文档核对设计动机、适用条件和代价。外部库具备某项能力只作对照 |

审计不更改发行物，不开启尚未使用的保留任务，不用单项行为通过替代[四轮收录条件](circuit-validation.md#四轮验证与收录条件)。本次未将新的实验组件纳入正式库。

## 回归与复现

原始用例用 `python3 -m experiments.stage91.baseline`。各专项报告给出独立命令。旧程序默认从 `target/v101/revised` 的下载件和构建矩阵取得，历史库从 Git 固定修订读取。开发版使用 `target/release/xumi`，本轮 SHA-256 为 `665d8a113b1c71ef988eb7d75f81fde9f7f0fb46b40ec4e7d70d7abc9e4d197e`。二者均显示 1.0.1，不能只靠版本号辨别。

开发版通过格式与 Clippy 检查。Rust 默认全目标通过 516 项，选装 ORC 通过 536 项，两者重复覆盖不可相加。默认留出的 10 项另在普通 release 构建上逐项运行并通过，包含存储向量、时序与容量保护，层次性能探针仅做自检。禁用默认特性运行库与两组提示测试通过 73 项，不据此承诺该裁剪版能运行全部标准库。Python 合并回归 822 个测试模块、3,412 项通过。另验第五阶段 52 项和双 RTL 补充集。未测此次改动的性能分布和新的物理器件。

```sh
cargo build --release --locked --bin xumi
cargo fmt --check
cargo test --locked --all-targets
cargo test --locked --all-targets --features llvm-orc
cargo clippy --locked --all-targets -- -D warnings
python3 -m experiments.stage5 --compiler target/release/xumi
python3 -m experiments.stage5.check_extra --compiler target/release/xumi
python3 -m experiments.stage34 --jobs 6
export XUMI_STORAGE_DIR="$PWD/target/stage91/storage"
export XUMI_STORAGE_MCU="$PWD/target/stage91/mcu.json"
mkdir -p target/stage91
python3 -m experiments.stage8b.storage --export "$XUMI_STORAGE_DIR"
python3 -m experiments.stage8b.mcu --export "$XUMI_STORAGE_MCU"
cargo test --locked --release --test expansion_limits --test hierarchy_perf --test sim_expansion \
  --test storage_mcu --test storage_vectors --test timing_preflight --test timing_scale \
  -- --ignored --test-threads=1
```
