# 编译、导入和输出

用[同一工程配置](project.md)核对依赖和导出，纯检查用[简短回执](stream-check.md)。直接生成器件镜像见[原生实现](implement.md)。

优先用工程指定的可信程序或 PATH 中的 `xumi`。在可信 Xumi 编译器源码根，可先运行 `cargo build --locked --release --bin xumi`，设 `x="$PWD/target/release/xumi"`、`std="$PWD/stdlib"`。不要求电路工程构建编译器，也不用 Python 原型。旧发行版与开发版可能同号，用实际的 `--help`、`explain` 和工程回放核对能力。

按宿主系统与架构选择 Actions 程序包。Windows 使用 `xumi.exe`，其他平台使用 `xumi`；解包后以包内 `stdlib` 为库根。先按 START.md 验证 Blink，勿将 Linux 专用的进程监管和原子回滚用于 Windows 或 macOS。

下列示例从技能根目录执行。`x` 是实际使用的 `xumi` 绝对路径，`std` 是配套标准库根目录的绝对路径（含 `catalog.toml` 和 `std/`）。仅在验收技能本身时才运行全部八例：`sh scripts/check-examples.sh "$x" "$std"`，使用 ORC 时在末尾加 `orc`。

## 单文件和多文件

```sh
"$x" assets/adder/adder.xum -P W=65 --emit signature
"$x" assets/pair/counter_pair.xum --lib assets/pair/counter.xum --sim assets/pair/test.jsonl
```

从顶层开始，每个普通子模块文件单独传一次 `--lib`。不要把候选和原版同时作为库文件传入。[计数器顶层](../assets/pair/counter_pair.xum)中 `left` 和 `right` 共用 [counter](../assets/pair/counter.xum) 的定义，寄存器相互独立。右侧只改 `START`；`counter[W = W, START = 1]` 中左侧是子模块形参，右侧在父模块求值。用 `实例名.输出名` 读取结果。

已有清单时优先沿用清单。下面的 [xumi.toml](../assets/lanes/xumi.toml) 为反序配置替换了测试向量：

```sh
"$x" project assets/lanes/xumi.toml --inputs
"$x" project assets/lanes/xumi.toml --matrix
"$x" project assets/lanes/xumi.toml --config reversed --emit sv
```

`--matrix` 跑声明的各项配置，根配置不会自动加入。多时钟测试加 `--events`。有 `xumi.lock` 时用 `--locked` 验锁；锁不匹配先查依赖变更，不要为消除报错直接 `--write-lock`。

## Xmake 工程

仅当工程使用 Xmake 时才需要插件。在 Xumi 源码根运行 `xmake addon --install ./integrations/xmake`（Xmake 3.1.1+），将 `XUMI` 设为编译器绝对路径。工程使用默认目标类型，显式添加规则：

```lua
target("pair")
    add_rules("@addon/xumi/build", {format = "verilog"})
    add_files("assets/pair/counter_pair.xum", {top = true})
    add_files("assets/pair/counter.xum")
    set_runargs("--sim", "assets/pair/test.jsonl")
```

以上路径相对技能根。运行 `xmake` 生成 `pair.v`，`xmake run pair` 应核对全部样本。多文件只标一个顶层；`format` 省略时为 `sv`，字级和门级网表分别用 `rtlil`、`gates`。清单工程改用 `add_rules("@addon/xumi/project")` 与 `add_files("xumi.toml")`，无需重复声明源码。插件调用同一个 `xumi`。

## 普通库和标准库

```sh
"$x" assets/signed/scale.xum --library-root assets/signed/lib --sim assets/signed/test.jsonl
"$x" catalog show std.stream.pipeline --type 'T=uint[8]' -P N=2 --std --library-root "$std"
"$x" assets/stream/pixel_pipe.xum --library-root "$std" --sim assets/stream/pixel_pipe.jsonl
```

- [用户库](../assets/signed/lib/local/math.xum)：`import local.math` 在显式根下对应 `local/math.xum`，`export product from "product.xum"` 的路径相对索引。[调用方](../assets/signed/scale.xum)写 `math.product`。也可直接指定 `--library local.math=assets/signed/lib/local/math.xum`。缺根报 `E_IMPORT`，不要猜测系统缓存。第一组向量表示四位的 −3 乘三位的 2，七位结果 −6 的无符号位型为 122。
- [标准库流水](../assets/stream/pixel_pipe.xum)：先查真实模块签名，再传载荷类型 `T = Pixel`。库只导出模块，不导出共享声明。接口按 `source` 声明，`sink` 反转方向。用 `connect` 连正向数据和反向就绪，放在写口、更新与输出之前。模拟器用扁平引脚名，例如 `src_valid`，按实际签名核对引脚。
- `--library-root` 是源码库根，`--extension DIR` 是显式器件或原语包，不能互代。普通仿真不需要厂商工具。不要把 Xumi 行为模型通过当作器件验证。

## 用一张表同步生成多份文件

`xumi expand fabric.xum.in --config three.toml -o fabric.xum` 展开普通硬件源码。给软件模板传同一张表：`xumi expand windows.h.in --config three.toml -o windows.h`。更新配置后两条命令分别加 `--check` 查旧文件；不通过时先确认没有手改，再去掉检查选项重新生成。

例如 TOML 分两行写 `N=2`、`BASE=[32, 128]`，模板如下。若把 128 改为 129，第 4 行应报 `E_REQUIRE`，坐标 `i=1`。

```text
#param N
#param BASE[N]
#for i in N
#require BASE[i] % 32 == 0
##define WINDOW_${i} ${BASE[i]}u
#end
```

用[分段接线](chains.md)明确缓冲、分组仲裁和换钟的先后，再按独立事务核对首项延迟和交付顺序。

## 导出硬件

```sh
out=$(mktemp -d)
"$x" assets/blink/blink.xum --emit v -o "$out/blink.v"
"$x" assets/blink/blink.xum --emit sv --map -o "$out/blink.sv"
"$x" assets/blink/blink.xum --verify-map "$out/blink.sv.map.json" --verify-sv "$out/blink.sv"
"$x" assets/blink/blink.xum --emit rtlil -o "$out/blink.il"
"$x" assets/blink/blink.xum --emit gates -o "$out/blink.gates.il"
"$x" assets/blink/blink.xum --emit netmap
```

`v` 为 Verilog，`sv` 为 SystemVerilog，`rtlil` 为字级 RTLIL，`gates` 为通用门级 RTLIL；后两者交给 Yosys 时常用 `.il` 后缀。门级直出不代表已做工艺映射。默认 RTL 注释保留来源；用 `--emit ir` 查逻辑，`--emit map` 查双 RTL 对应关系。输出文件与输入分开存放。需要交付 RTL 时，用对应语言模式解析，再用同一组独立预期验行为。

需要一种 RTL 和对应位置时，`--map -o FILE` 新建 `FILE` 与 `FILE.map.json`（两者均须不存在）。选 `--emit v` 时用 `--verify-v` 核对文件；注释和仿真选项须与生成时一致。只给 `--verify-map` 不读 RTL 文件。旧版不认识 `--map` 时分开生成 RTL 和双格式 `--emit map`。

用 [`xumi export`](export.md) 交付固定配置的 RTL、映射和独立测试台。要让下游自行改宽度，见[参数化 SV 和接收端例子](parametric.md)。

## 反复改参

用同一个进程，一行一份完整的 JSON 请求。切换参数时换用对应的独立预期；单次命令更短时不必开会话。

```sh
"$x" --session-v1 <<'JSONL'
{"version":1,"top":"assets/lanes/lanes.xum","params":{"REVERSE":false},"sim":"assets/lanes/test.jsonl"}
{"version":1,"top":"assets/lanes/lanes.xum","params":{"REVERSE":true},"sim":"assets/lanes/reverse.jsonl"}
JSONL
```

逐行查 `ok`、`diagnostic`、`rebuilt`、`reused` 和 `trace` 末行。复用编译结果不等于沿用上次仿真状态。用 `"$x" compat describe` 查引擎；只有启用 LLVM ORC 的构建才能显式使用 `--engine orc` 或 JSON 的 `"engine":"orc"`，核对实际返回的引擎。
