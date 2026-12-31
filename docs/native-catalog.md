# 用 xumi 查看库并生成绑定

要知道一次例化的真实端口宽度，直接把参数交给 `xumi catalog show`。它用当前程序的 Rust 前端展开模块及其依赖，不调用第二个编译器，也不需要 Python、临时源码文件或网络。

```sh
cargo build --release --locked --bin xumi
xumi=target/release/xumi
"$xumi" catalog show std.queues.fifo --library-root stdlib -P W=17
"$xumi" catalog list --catalog stdlib/catalog.toml
"$xumi" catalog check --std --library-root stdlib
"$xumi" catalog select std.flow std.bits --library-root stdlib --json
```

第一行查询的 FIFO 有 17 位输入和输出，深度沿用 3。批量检查直接读取[标准库清单](../stdlib/catalog.toml)。当前结果为 `Checked 40 public signatures in 7 libraries (55 files)`，文件数含库索引和私有模块。24 项按模块默认值展开，另 16 项列出实际使用的类型样例。

## 给泛型组件指定载荷

```sh
"$xumi" catalog show std.stream.fifo --library-root stdlib --type 'T=sint[17]' -P D=5
"$xumi" catalog show std.stream.fifo --std --library-root stdlib --json
```

第一条显示 `src_data` 与 `dst_data` 都是 `sint[17]`，`used` 是 `uint[3]`。`--type 名称=类型` 可重复传入不同形参，支持 `bit`、`uint[N]` 和 `sint[N]`，N 为十进制正整数。要查询调用者的记录、枚举和数组，请在该工程中实际例化并查看 `--emit ir` 中的 `type_parameters`。

第二条读取标准库清单中的类型样例，返回 `"sample": {"T":"uint[8]"}`。这是目录检查用的一次特化，**不为模块设置默认类型**。在源码中仍须显式传入 `T`。只传 `--library-root stdlib` 不读取清单，此时省略 `--type` 就会报缺少类型实参。

清单作者可以在 `[samples]` 中按完整公开成员名提供样例：

```toml
[libraries]
"local.packet" = "packet.xum"

[samples]
"local.packet.buffer" = { T = "uint[8]", Reply = "bit" }
```

`show` 中的 `--type` 逐项替换样例，未替换的项标为 `sample`。实际类型见 `signature.type_parameters`。批量 `check` 列出用过的 `samples`，遇到选中库的陈旧样例、私有成员、非法类型、约束冲突或模块体错误会失败。样例不进入 `select` 导出的工程绑定。

## 同宽引脚也能看出布局

从明确给出的[用户库索引](../examples/sampling/samples.xum)查询：

```sh
target/release/xumi catalog show demo.samples.readout \
  --library demo.samples=examples/sampling/samples.xum
```

`request_words` 的物理类型是 `uint[24]`，同一行还列出 `request.words: Grid[2,3]: sint[4]`。另传 `-P ROWS=3 -P COLS=2` 时仍是 24 位，但两轴已变。具名类型的文本提示在 `be9e8d3a` 加入；机器调用仍从 `--json` 的 `signature.inputs.request_words.layout` 取得完整结构。查询者不必导入库里的声明。

## 选择作用域

- `--library-root DIR` 配合显式键使用。如 `show std.queues.fifo` 先查 `DIR/std/queues.xum`，再按它的声明加载成员。允许传多个根，歧义和精确绑定规则与[普通源码库](logical-libraries.md)相同。只有根而没有键时不扫描目录。
- `--catalog FILE` 读取含 `[libraries]` 和可选 `[samples]` 的 TOML 文件。键含点时用引号；索引路径相对清单所在目录，不能是绝对路径。可以多次传入不同清单。
- `--std --library-root DIR` 是 `--catalog DIR/catalog.toml` 的简写，只接受一个明确的目录。只传 `--std` 会报错，不会隐式查找可执行文件旁或源码旁的目录。
- `--library KEY=FILE` 直接绑定一个键。相对路径从工作目录起算。精确绑定之间不能重复，包括与清单重复。
- 传入逻辑键时只加载可达的库。即使两个库声明了相同的库名或模块名，也按各自的完整逻辑键解析。依赖的私有成员仍会读入，但不会变成公开入口。

例如将 `keys.toml` 和库放在一起：

```toml
[libraries]
"local.math" = "blocks/math.xum"
"common.words" = "common/words.xum"
```

```sh
# 库的实际例子和定义见 stdlib/。只读操作，不会写入工程文件。
"$xumi" catalog list --catalog stdlib/catalog.toml std.flow
"$xumi" catalog select --catalog stdlib/catalog.toml std.flow --toml examples/std
```

第二条命令打印可用于 `examples/std` 内清单的片段。若选中库还导入其他逻辑库，片段也包括这些绑定；只按相对路径导入的依赖不另造键。若索引名经过符号链接，输出 TOML 可能改变成员路径的解析基准，因此拒绝这种转换，需显式提供实际路径。

## 四种操作分别保证什么

| 操作 | 输出与边界 |
| --- | --- |
| `list [KEY...]` | 只读头部，按键列公开模块，不能据此判定模块体合法。`--json` 给出索引和各公开成员的来源及摘要 |
| `show KEY.MODULE [-P NAME=VALUE] [--type T=WORD]` | 对指定成员做实际特化。输出域、边沿、复位、约束、引脚类型和位置。`--json` 返回 `member`、`sha256` 与完整 `signature` |
| `check [KEY...]` | 按默认数值参数和清单中的显式类型样例逐项展开选中库的公开模块。`--json` 返回 `status`、`keys`、`sources` 和 `checked`。它不验证所有合法参数、仿真或硬件行为 |
| `select KEY...` | 按实际依赖闭包输出可复制的 `--library` 参数。脚本使用 `--json` 获取参数数组，不要再次拆词。`--toml DIR` 按已有目录计算相对路径，与 `--json` 互斥 |

`show` 和 `check` 可以传入 `--image NAME=FILE`。没有类型样例的[泛型模块](stage-115.md)可用 `list` 列出，目录不猜测实际类型。

成功返回 0。超出声明验证范围的合法参数仍可展开，提示写到标准错误。错误返回 1，标准输出为空，标准错误为含 `status=failed`、`code`、`message` 的 JSON。例如查询私有的 `std.memory.read_copy` 报 `E_VISIBILITY`；公开模块的约束失败报 `E_SIGNATURE`，消息中带原始错误码和源码位置。

## 兼容与隔离验证

[原生命令](../src/catalog.rs)初版为 `62a44538`，支持类型样例始于 `fef1aa7d`。原 Python 入口保留，开发树也读取标准库根中的同一份清单。[旧路径](../xumi_tools/catalog/std.toml)保留供显式旧调用和历史材料使用。新增、移除或移动索引时同步更新两个目录的相对路径，执行：

```sh
cargo test --locked --test catalog_cli --test source_graph --test library_roots --test diff_cli
```

[回归用例](../tests/catalog_cli.rs)核对同名库、传递依赖、私有成员、未使用映射、镜像、参数提示、异常和真实调用，另查新旧映射一致性。第 125 阶段对照旧工具时，22 个公开模块的默认 `show` 文本和 JSON、列表、批量检查、选择结果、TOML、超范围提示及自定义 ROM 均一致。历史名字、缺少镜像等拒绝按错误码比较。原生入口不用旧工具的 `--compiler` 参数。

第 126 阶段增加 [`std.stream`](../stdlib/README.md#传递带类型的数据)，旧入口遇到类型样例或显式类型时使用原生目录。Linux x86-64 下，用 `fef1aa7d` 的 release 程序在只读、断网且没有 Python 的环境执行四种操作。27 个公开签名均完成检查；缺少类型、超出宽度上限、引用私有模块都被拒绝。改为显式 `sint[17]` 后展开成功。`select` 给出的绑定可直接编译[传感器示例](../stdlib/README.md#传递带类型的数据)，端口保留 15 位 `Reading`。

用 `sh experiments/stage125/standalone.sh "$jit"` 复测[静态 ORC 程序](stage-7d3.md#静态单文件构建)。只挂载程序和原始输入，检查新旧两种 FIFO、缺失和超限的类型、私有成员、全目录签名与恢复。宿主机上的兼容对照和测试驱动不是运行时依赖。
