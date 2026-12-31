# 48e　用普通 Xumi 在 64 位两侧复用位操作

## 事前判据

[48a](../stage48a/README.md) 的 F33 处理单次移位和重复。F03 的运行时选择和 F07 的符号填充还要和距离合法性、写回策略配合。尝试放在普通库，编译器不识别库名。旧 [XShift](../stdlib/std/XShift.xum) 固定支持 1～64 位，用 65 位复查拒绝位置。

- `std.words.XWideShift[W,K]` 给出完整距离的逻辑左移和可选符号填充右移。距离达到 W 后用零或原符号填满。K 可小于字宽所需的下标位数。
- `XRotate[W,K]` 同时返回左右循环结果。仅 0 至 W−1 合法。非法时 valid 为 0，两路输出保持输入位型。K 至少为 bits(W−1)，不对移量取模。
- `XWindow[W,N,K]` 提取和替换从低位偏移量起的 N 位，1 ≤ N ≤ W，K 至少为 bits(W−N)。合法时同时返回原字段和更改后的整字。若末位落在字外则 valid 为 0，字段清零、整字不变，禁止只改一部分。
- 三个模块全为组合。1、3、17、64、65、129 位，含单比特和全字窗口。覆盖最后合法位置、首次非法位置、低位相同但高位单独置位的超宽距离。分别以逐位索引、整数除法与列表替换计算期望。
- 两个工程分别处理跨字尾的有符号采样调幅和带状态的循环槽请求发放。对照普通库与无库的 F33 表达式，比较同一输入的交付与沿后状态、真实 FF、组合单元和级数。复查复位、暂停、回卷和非法访问。
- 在隔离目录逐处注入错误，核对实际失败引脚、时刻和位值。解释器、ORC、双 RTL、两级直接网表均对照同一独立模型。综合使用 Yosys 的通用流程，综合前后分别用 Icarus 重放。超出 ORC 地址或中间位宽限制的受控拒绝不计为成功仿真。器件时序、物理验证、未知位传播另计。

## 从仓库根复测

Python 3.10+、Yosys 0.52、Icarus 12、Rust 与 LLVM 21。候选源码固定于 `b646cc6`。使用 [48a](../stage48a/README.md) 的 `experimental-word-ops`，或后续已启用相同语义的构建。迁移后库入口为 [words.xum](../stdlib/std/words.xum)。指定其他副本时加 `--library /path/to/words.xum`。

```sh
cargo build --locked --release --bin xumi --features experimental-word-ops --target-dir target/words
cargo build --locked --release --bin xumi --features experimental-word-ops,llvm-orc --target-dir target/wordjit
python3 -m unittest discover -s experiments/stage48e -t .
python3 -m experiments.stage48e --compiler target/words/release/xumi \
  --orc target/wordjit/release/xumi --library stdlib/std/words.xum --jobs 4 --compare
python3 -m experiments.stage48e.aliases --compiler target/words/release/xumi
```

加 `--quick` 省去综合和外部回放，另加 `--json target/words.json` 保存本次数据。每个特化都在独立目录使用同一组相对文件名，直接模块按源码编译，两个工程经逻辑名导入。对比时只允许更换可执行程序的 SHA-256。独立的别名实验默认每次 vvp 限时 15 秒，用 `--timeout 300` 可延长，不能把超时计作通过。见[报告](../../docs/stage-48e.md)。

## 保留全距离合法性时能否缩小网络

以下命令接前述两份构建。首项在副本中改写两个模块，分别保留原判断和把完整距离拆成高位、低位判断。只在合法时采用缩窄的移动结果。第二项检查原库与改写是否对所有已知输入等价。第三项通过四态硬件回放比较每一条输出，并对照全部已知补全。

```sh
python3 -m experiments.stage48e.narrow --compiler target/words/release/xumi \
  --orc target/wordjit/release/xumi --compare
python3 -m experiments.stage48e.proof --compiler target/words/release/xumi --compare
python3 -m experiments.stage48e.four --compiler target/words/release/xumi --compare
```

改写生成器与证明均从实际标准库读取源码。保存的 [SAT 证据](proof.json)和[资源数据](narrow.json)按 SV 文件摘要配对。复查[四态反例](four.json)时，输入顺序按 data_in、amount 或 offset、若有 replacement，输出顺序为 valid、left 或 extracted、right 或 updated。每个字段以最高位在前书写。
