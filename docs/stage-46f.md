# 46f　从逻辑库找到可用组件

**现行标准库用 [`xumi catalog`](native-catalog.md) 选择库、查接口和生成工程绑定。** 本页保留早期配套工具及其[试验目录](../experiments/stdlib/catalog.toml)的 14 组库、45 个公开模块。复查这些组件时显式指定试验目录，`--std` 指向[当前目录](../xumi_tools/catalog/std.toml)。工具读取 Rust 编译器实际解析和展开的结果，默认不加载任何库。以下命令从仓库根运行，使用 Python 3.11+ 和可信的 `target/release/xumi`。其他构建可在子命令后加 `--compiler 路径`。

## 找到并使用组件

```sh
cargo build --locked --release --bin xumi
python3 -m xumi_tools catalog list --catalog experiments/stdlib/catalog.toml
python3 -m xumi_tools catalog show --catalog experiments/stdlib/catalog.toml std.coding.XPopCount -P W=32
python3 -m xumi_tools catalog show --catalog experiments/stdlib/catalog.toml std.crossing.XAsyncFifo -P W=10 --json
python3 -m xumi_tools catalog check --catalog experiments/stdlib/catalog.toml
```

`show` 的名字为完整的 `逻辑键.公开模块名`。第一份查询得到 32 位输入、6 位计数输出和 `W <= 64` 的约束。改成 `W=65` 会在展开时失败。第二份查询包含两个上升沿域、低有效异步断言和同步释放、各端口的所属域及宽度。接口来自当前实参。协议、延迟和资源仍要查组件说明。

| 逻辑键 | 公开数 | 适用场景与调用例 |
| --- | ---: | --- |
| `std.bits` | 2 | [掩码合并、最低置位](../examples/std/MaskedPick.xum) |
| `std.numeric` | 3 | [扩位、饱和窄化和最近偶数舍入](../examples/std/Quantize.xum) |
| `std.arb` | 1 | [双源轮询](../examples/std/GrantPair.xum) |
| `std.flow` | 2 | [一级寄存和切断反压路径](../experiments/stdlib/std/README.md) |
| `std.storage` | 1 | [组合读同步写队列](../examples/std/StoredFifo.xum) |
| `std.cdc` | 1 | [稳定单比特电平采样](../examples/std/LevelMonitor.xum) |
| `std.queues` | 5 | [同步读 FIFO、缓冲、分叉、汇合与使能延时](../experiments/stage46a/SampleTap.xum) |
| `std.coding` | 8 | [格雷码、独热、选择、计数与归约](../experiments/stage46b/README.md) |
| `std.control` | 5 | [计数、边沿、脉冲与粘滞状态](../experiments/stage46c/BurstMonitor.xum) |
| `std.math` | 6 | [进借位、补码与移位](../experiments/stage46d/README.md) |
| `std.crossing` | 3 | [跨域事件、异步 FIFO 和启动等待](../experiments/stage46e/SensorHub.xum) |
| `std.product` | 2 | [无符号和补码全积](../examples/stage46h/Products.xum) |
| `std.memory` | 3 | [银行选择和同址掩码读写](../examples/stage46i/LineTap.xum) |
| `std.words` | 3 | [宽位移、循环与动态位段](../experiments/stage48e/DispatchRing.xum) |

选中所需的逻辑键，生成可复制到命令行的参数，或相对于某个已有工程目录的 TOML 片段。两个命令都只写标准输出。

```sh
python3 -m xumi_tools catalog select --std std.bits
python3 -m xumi_tools catalog select --catalog experiments/stdlib/catalog.toml std.math std.numeric --toml examples/std
```

第一条输出 `--library std.bits=stdlib/std/bits.xum`。在 [MaskedPick.xum](../examples/std/MaskedPick.xum) 内写 `import std.bits as bit_ops`，再用 `bit_ops.mask_merge` 调用。这里的 `bits` 是保留词，需要局部简称。可以直接运行这份调用者。

```sh
target/release/xumi examples/std/MaskedPick.xum --library std.bits=stdlib/std/bits.xum \
  --sim examples/std/MaskedPick.jsonl
```

第二条输出如下。将相应行放进该目录下工程清单的 `[libraries]` 中。如果表头已存在，保留一份即可。工程构建、依赖冲突和锁校验沿用[原工具](logical-project.md)。

```toml
[libraries]
"std.math" = "../../experiments/stdlib/std/math.xum"
"std.numeric" = "../../experiments/stdlib/std/numeric.xum"
```

脚本推荐使用 `select --json` 取得完整参数数组，避免按空白拆分文件名。下面直接把正式流控库的选择结果用于现行示例。

```python
import json, subprocess, sys

flags = json.loads(subprocess.check_output([
    sys.executable, "-m", "xumi_tools", "catalog", "select",
    "--std", "--json", "std.stream",
]))
subprocess.run(["target/release/xumi", "examples/std/GrantPair.xum",
                *flags, "--sim", "examples/std/GrantPair.jsonl"], check=True)
```

## 加入自己的库

可以重复指定 `--library KEY=FILE`，基准为当前目录。下面把同一个源码库绑定到自己选择的名字。已有工程中的 `import` 要使用对应的键。

```sh
python3 -m xumi_tools catalog list --library mine.bits=experiments/stdlib/std/bits.xum
python3 -m xumi_tools catalog show --library mine.bits=experiments/stdlib/std/bits.xum mine.bits.XFirstOne -P W=16
```

也可以传 `--catalog FILE`，每个文件只含一个 `[libraries]` 表，路径相对于该文件。表名与工程片段一致。新库按[自定义库教程](source-libraries.md#从零创建库)编写。选择 `--std` 相当于传 `--catalog xumi_tools/catalog/std.toml`，可以和其他映射混用。`std` 没有保留含义。重复绑定同一个键会失败，不能静默覆盖。要换掉某一项，直接提供自己的映射表。

- `list` 和 `check` 不带键时查询本次提供的全部映射。给出键时只加载这些根以及它们引用的依赖。两个不同键可以指向两个同名库。未选中的库不参与展示。
- `list` 读取库声明及成员头。`show` 展开指定公开成员。`check` 逐一展开所选根的公开成员，使用默认参数。显式镜像可通过 `--image NAME=FILE` 提供。没有单独展开未到达的私有实现。检查不会修改库、工程或锁。
- `select` 至少需要一个键，返回根及传递引用所需的逻辑绑定。路径导入保留在源码中。默认文本按 POSIX shell 引用参数。`--toml` 要求传入项目目录和解析后的索引路径，以免符号链接令工程清单和原命令以不同目录解释成员。
- [实现](../xumi_tools/catalog/__init__.py)在临时目录生成仅含选中导入的模块，固定每个键的本地简称。复用工程工具的 `--emit sources` 回读及来源摘要校验。查询签名时将同一导入模块作为额外输入，让 Rust 正常处理同库私有引用。检查签名的模块身份和源码路径，并在返回前再次核对已加载文件摘要。私有名和不存在的名字都无法作为公开查询目标。没有扫描本地目录或下载源码。

## 验证

[事前登记](../experiments/stage46f/README.md)在 `1702e7b`。原始盘点（`0e4b47c`）含 11 份库声明、37 份公开模块、2 份私有模块。37 份逻辑键签名均对照直接传入所属索引的编译结果。去除库身份差异后其余字段相同。用户命令只列公开成员，回归另外检查两个私有来源。

原先十个调用者均用 `select` 返回的参数数组构建并从 IR 核对实际实例的来源，覆盖全部 11 个键。前五个既有工程另用原激励复测，含 30 个隐式样本和 59 个显式事件。新增五个调用者在这里仅查展开与来源，行为验证见各自工程。另在临时目录构建两个同名用户库，使用带引号、空格与非 ASCII 的目录。命令行和生成的工程清单各通过同一组 16 个输入，项目带锁重建的产物相同。试图跨库调用私有成员报 `E_VISIBILITY`。

```sh
python3 -m unittest discover -s experiments/stage46f -t .
python3 -m experiments.stage46f --compiler target/release/xumi --compare
```

采集用的二进制 SHA-256 前缀为 `d7c506d0`。另用 `abea642` 的默认构建（`bee3e368`）重放，37 份签名、10 个调用者结果相同，两个构建各通过 10 项单测。

加入全积和掩码存储后，第二次盘点（`2bd3fc7`）含 59 份源码，逐一核对 13 份声明、42 份公开签名、4 个私有成员和 [13 个调用者](../experiments/stage46f/evidence.py)。用 `bee3e368` 生成，再用 `ddbbd09c` 交叉检查。新增调用者在目录测试中只查绑定与特化。

纳入 `std.words` 后，[完整盘点](../experiments/stage46f/results.json)核对 63 份源码、45 个公开组件和 15 个调用方。`e0306283` 和 `38b858a2` 的接口与调用结果相同。目录工具遵循当前编译器能力，使用旧构建加载新库会在展开新调用时失败。

`--compare` 单列编译器摘要差异，其余来源、接口和调用结果须匹配。只读检查不测综合与时序，也不承诺版本兼容。
