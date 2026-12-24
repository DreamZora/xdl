# 6c · 单模块主时钟检查

**Rust 0.4.0 支持单模块、单场景的主钟声明和频率一致性检查。** 只声明主钟不会为端口设置激励，也不会改写触发沿、复位、分频或跨域规则。编译器输出 [L0 源码检查](target-extensions.md)，不加载器件模型，不执行 STA。

## 如何选择写法

| 需求 | 写法 |
| --- | --- |
| 硬件接口的周期固定 | 在输入端口写 `in clk: clock @period(20ns)` |
| 频率跟随参数 | 在模块常量之后、域或逻辑之前写 `timing clock clk = hz(CLK_HZ)` |
| 由板卡指定频率并核对参数 | 保持 [Blink 源文件](../examples/blink/next.xdl)不变，显式传入 [板文件](../examples/timing/board50.xdlt) |

通常选择其中一种。[带两处声明的 Blink](../examples/timing/Blink.xdl)用于测试合并。固定的 `@period(20ns)` 也会参与检查，因此换板示例使用原版 Blink。

```sh
cargo build --release --locked
bin=target/release/xdl
"$bin" examples/timing/Blink.xdl --timing examples/timing/board50.xdlt --emit timing
"$bin" examples/blink/next.xdl --timing examples/timing/board100.xdlt --emit timing
"$bin" examples/blink/next.xdl -P CLK_HZ=100000000 --timing examples/timing/board100.xdlt --emit timing
```

三个调用依次展示合并、换板漏改参数和修正后的结果。第二次预期退出 1，指出 `board100.xdlt:3:5` 的要求、`next.xdl:1:14` 的参数和 `board100.xdlt:2:5` 的主钟。板卡输入 100 MHz 与分频逻辑所用的 50 MHz 相差两倍。由该设计的 `HALF` 可算出 LED 将按 2 Hz 闪烁。编译器只报告频率和比例，不推断任意输出的功能。第三次得到 10 ns 周期，分频参数也随之更新。

### 声明和检查规则

- `timing { … }` 可写多条 `clock` 和 `require`，外置文件以 `timing for 模块名 { … }` 包裹同样的条目。可重复传 `--timing 文件`。只读取显式选择的文件，规范化路径相同的文件只加载一次。目标模块必须匹配。没有文件扫描、覆盖优先级或按频率自动关联。
- 时钟右侧可写 `50MHz`、`20ns`、`period(20ns)`、`hz(CLK_HZ)`。属性只接受时间量。单位紧跟十进制数，时间支持 `fs ps ns us ms`，频率支持 `Hz kHz MHz GHz`。可用小数和数字间的下划线。周期和频率必须为正。`hz(…)` 接受单个自然数字面量、参数或已展开的模块常量。
- 默认上升沿在 0，下降沿在半周期。指定波形可用 `period(10ns, rise = 0ns, fall = 4ns)`，要求 `0 ≤ rise < fall < period`。同一输入的所有定义必须精确匹配周期和两个沿。显式指定的 50% 波形与默认值相同时也能合并。同一物理输入供两个边沿域使用时只建一个钟。
- `require hz(CLK_HZ) == frequency(clk)` 在全部主钟声明合并后执行。它只检查已有主钟。没有匹配的声明时报告 `E_TIMING_TARGET`。参数名本身不会建立检查关系。多个独立输入同频也保持各自身份。
- 所有编译、导出和仿真模式都检查约束，出错时停止，不生成新产物。文件读取失败报 `E_TIMING_FILE`，不支持的条目报 `E_TIMING_UNSUPPORTED`。裸 `@period` 仍可作数据端口的域名。`timing` 只在声明上下文有特殊含义。注释不生成约束。

### 如何阅读报告

`--emit timing` 输出 `xdl-timing-v1` JSON，可用 `-o` 保存。[绑定器](../src/timing/bind.rs)使用展开后的参数与常量，按当前特化的时钟输入合并。[报告](../src/timing/report.rs)由独立的 Timing IR 生成，`--emit ir` 仍只导出硬件图。Rust 调用方可用 `compile_with_timing` 传入外置文件名与文本，读取返回值的 `design`、`timing` 和 `timing_json()`。

| 字段 | 含义 |
| --- | --- |
| `scenario`、`instance`、`parameters` | 当前场景固定为 `default`，唯一实例为顶层，列出实际特化参数 |
| `clocks` | 每个已约束输入一项。周期与沿以 ns、频率以 Hz 表示，数值为整数或约分后的分数字符串。3 Hz 的周期写作 `"1000000000/3"`。仅在所有来源均省略波形时 `default_waveform` 为真 |
| `declared_at`、`sources`、`requirements` | 端口声明、每个约束来源和已核对的频率要求。行列从 1 开始，结束列不含末端。要求中的 `defined_at` 指向源模块的参数或常量定义 |
| `unconstrained_clocks`、`unconstrained_io` | 没有主钟定义的时钟输入和没有 I/O 时序预算的其他端口。默认 Blink 加板文件后依然列出 `rst` 和 `led` |
| `clock_relations`、`exceptions`、`sta` | 固定为 `unverified`、空数组、`not_run`。退出零只说明所给声明在 L0 一致，不能据此判断路径覆盖或时序收敛 |

## 验收范围

用[默认 Blink](../examples/blink/next.xdl)、[三入口示例](../examples/timing/Blink.xdl)与 [LevelBridge](../examples/clocks/level.xdl) 验收 L0 源码约束。独立预期见[验收清单](../experiments/stage6c/cases.py)。先固定以下结果，再对真实编译器逐例核对。

| 输入 | 预期 |
| --- | --- |
| 单用 `@period(20ns)`、`timing clock clk = hz(CLK_HZ)` 或 [50 MHz 板文件](../examples/timing/board50.xdlt) | 都只创建一个 `Blink.clk`，周期 20 ns，默认上升沿 0 ns、下降沿 10 ns |
| 三种入口同时使用 | 仍只有一个主钟，保留属性、模块声明和文件三处来源。另有一条参数一致性检查 |
| 原 Blink 改用 [100 MHz 板文件](../examples/timing/board100.xdlt) | 默认 `CLK_HZ` 仍为 50 MHz，须报告板文件的 `require`、参数位置和两个频率。显式传 `-P CLK_HZ=100000000` 后为 10 ns |
| 周期或波形不一致 | 报 `E_TIMING_CONFLICT` 并给出两处来源。交换外置文件加载顺序，结果相同 |
| 0.5 ns 与 500 ps、3 Hz、显式 4 ns 下降沿 | 等价声明合并，3 Hz 对应精确的 1/3 秒，自定义波形保留 |
| 注释、同频不同源、改名为 `period` 和 `timing` 的域 | 注释不建钟，两个时钟输入保持独立，不推断例外，不改变采样沿或跨域检查 |
| 非法属性、量纲、目标、缺文件或超出范围的约束 | 退出非零，指出原因与位置。`tick` 是使能，不得用作主钟 |

```sh
python3 -m unittest discover -s experiments/stage6c -t .
python3 -m experiments.stage6c --compiler target/release/xdl --json target/6c.json
```

外置约束不得改变硬件图、双格式 RTL 或仿真结果。L0 不执行静态时序分析，不创建假路径。层次连接与接口预算在 [7b](roadmap.md#第七阶段验收) 验收。

## 实测结果

编译器修订 `d00e029`，Rust 1.93.1，Linux x86-64，Python 3.14.4。普通 release 与静态候选的 [22 项结果](measurements/stage-6c-acceptance.csv)一致，10 个正例和 12 个负例均满足预期。三入口合并后，忽略硬件源位置的 IR 相同，关闭来源注释的 SV、Verilog-2001 逐字节一致，4 拍短测与独立预期一致。保留板卡频率，改 `BLINK_HZ=12500000` 可在两个非复位沿后观察第一次翻转。改名并加约束后的 LevelBridge 通过 [59 个独立事件](../examples/clocks/level.jsonl)，非法跨域直连仍被拒绝。

静态 PIE 为 2,709,688 字节，`readelf -l -d` 未见 `INTERP` 或 `NEEDED`。清空环境后可读取三种声明并生成报告。静态版 SHA-256 为 `1d4577d01ad7ce3ee89659bf584e2ed9502103789a3a9c607fe82c4b2bd774e4`，普通版为 `689644b7e8bd12b86795961a03573d2a95e36429735471b6212fa4558e3d1cfe`。
