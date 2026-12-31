# 第 137 阶段：按声明解包，按类型清零

接收外部原始字时，先在端口边界把它解释为本模块的记录。内部保持记录类型，只在真正需要位串的地方再用 `pack`。例如[遥测模块](../experiments/stage137values/telemetry/telemetry.xum)：

```xumi
struct Sample { sensor: uint[2], value: sint[W], fault: bit }
array Pair[2]: sint[W]

sync rising(clk) reset high(rst) {
    reg latest: Sample = Sample.zero
    reg history: Pair = Pair.zero
    let item = unpack(Sample, raw)
    let keep = capture & !item.fault
    let shifted = Pair(cat(history[0], item.value))
    next latest = clear ? Sample.zero : (capture ? item : latest)
    next history = clear ? Pair.zero : (keep ? shifted : history)
}
```

初值表示触发复位时写入的位型，不保证复位前已知。这里同步高复位优先于显式清零和接收。清零不是无效标记；如果协议需要 `valid`，应单独定义它。

## 边界和错误

- `Sample.zero`、`Pair.zero` 分别是对应记录、数组的全零值。嵌套字段也全为零，枚举字段对应第一项。直接写 `Operation.zero` 仍然查找名为 `zero` 的枚举成员，不改其编码。具名值不充当编译期自然数。
- `unpack(Sample, raw)` 要求已定型的 `uint[$packed_width(Sample)]`。位宽不符、`sint`、`bit`、裸数字或别的具名值都报 `E_TYPE`。布局由声明决定，第一字段占高位。它不补位、不交换字节、不验证枚举编码，也不添加寄存器或组合运算。用 `enum_valid` 显式处理保留码。
- 结果保留名称、字段类型和原字的逐位已知性。两个等宽异名的记录不能直接互赋。显式 `pack` 后只剩位串，外部协议的字段顺序仍须独立核对，类型检查无法识别错位的裸字。
- 解包目标必须是本模块定义的具体记录，不能是形参，也不能在记录或数组中嵌入不透明形参来绕过检查。通用模块仍可用 `T.zero`。数组的既有显式位串构造 `Pair(raw)` 不变；`unpack` 不作为第二套数组构造。模块内已有同名类型和函数仍优先解析。

## 从手写切片迁移

基线 `147caff2` 在记录初值 `Item.zero` 报 `E_TYPE`；换回显式字段后，`unpack(Item, raw)` 报 `E_CALL`。冻结实现 `7be533d6` 在[最小电路](../tests/whole_values.rs)中覆盖了同宽错型、同宽异形数组、嵌套形参、保留码和同名函数；[编辑器](../tests/editor_navigation.rs)核对解包和清零的类型引用及改名。

两个工程各按「原写法 → 记录清零 → 数组清零 → 直接解包」逐项切换，逐次与独立模型及同一路径硬件成本对照。使用默认调试构建、Yosys 0.52、Icarus Verilog 12.0。解释和错误恢复在只挂载二进制、基础系统库和显式输入的隔离环境中执行；外部仿真分别回放四种输出综合前后。

| 电路 | 每版输入 | 触发器位 | 组合单元 | 最长组合级数 |
| --- | ---: | ---: | ---: | ---: |
| 遥测，1 位读数 | 55 拍 | 6 | 9 / 8 | 5 / 4 |
| 遥测，5 位读数 | 775 拍 | 18 | 30 / 20 | 11 / 7 |
| 遥测，65 位读数 | 151 拍 | 198 | 386 / 200 | 19 / 11 |
| 命令译码，8 位指令 | 1,542 个事件 | 10 | 10 / 9 | 3 / 3 |

斜线前为 Verilog、SystemVerilog 和字级 RTLIL，后为门级 RTLIL。四种写法在同一路径成本相同。这里是 `synth -flatten -noabc` 后的通用逻辑深度，不代表布线时序。

- [遥测](../experiments/stage137values/telemetry/README.md)：另将 5 位读数的故障位从最低位移到最高位，每版再跑 775 拍。只改记录顺序，手写版在第 2 拍失配，需再同步三处切片，直接解包只改一处声明。漏清历史在第 6 拍沿后被发现。错误撤销后产物与轨迹恢复，热修改与干净构建一致。
- [命令译码](../experiments/stage137values/decoder/README.md)：减少一个只为解包而存在的单元素数组和两次索引。首次复位前只改高半字，第 2 个事件得到 `0110xxxx`；其中 `Operation.zero` 是编码 1。第 4 个事件保留非法码 3，不发请求。替换为同宽异名记录在编译时拒绝。

[第三、四轮](stage-137-value-hold.md)按[预登记](../experiments/through142/README.md)检查 641 拍路线表和两对独立修改。路线表只用一个接口字就能解码为记录，记录和数组清零分别用于擦除和清表。两对修改各验证 1,025 拍，原写法和整体值写法均为 2/2 首稿通过。没有据此推断效率提升。

建议把记录和数组的具名全零值、具体记录的显式解包作为 [F08 布局](language-feedback.md)的语言能力。库模块不能读取调用方字段；生成切片仍需维护第二份位序定义。位型解释和清零由前端检查，协议合法性归工程。

## 复测

```sh
cargo test --locked --test whole_values --test named_data --test word_payloads --test payload_types --test array_updates --test pure_functions --test editor_navigation
cargo build --locked --bin xumi
python3 -m experiments.stage137values.telemetry target/debug/xumi
python3 -m experiments.stage137values.decoder target/debug/xumi
```

后两条是宿主复验入口。仅运行示例电路时，直接使用各工程 README 中的 `xumi` 命令。
