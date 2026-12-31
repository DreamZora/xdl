# 第 92 阶段　共享声明模板实验归档

**已放弃原生共享声明。** `#use` 从未进入 Xumi 编译器或解释器。其模板实现已从正式工具移至 [experiments/stage92/shared_tool](../experiments/stage92/shared_tool/)，仅供复测。正式的 [`xumi_tools expand`](stage-47a.md) 保留有界循环和条件展开，`--library-root` 只用于让编译器解析普通模块导入。正式工具不读取声明片段。

## 结论与替代方案

[两个工程](stage-92-sharing.md)中的多个模块各自定义了相似的记录、方向接口和纯函数。曾尝试用模板统一修改这些定义。工具能发现未更新的输出，却无法判断各处是否应当一起改变。以区间上限为例，若要求监测和译码同时包含上限，只修改监测端有 288/4,096 组结果错误。若只要求监测端包含上限，统一修改同样会出错 288 组。见[反向试验](stage-92-sharing.md#反向试验)。

迁移已有模板时，把片段中的类型、接口和函数放回使用它们的模块，移除 `#use`，重新编译各使用方并核对接口与行为。若两处判断确实应一起变化，可用同库私有组合模块封装并分别例化。需要跨库复用电路时，通过[逻辑库](logical-libraries.md)显式导入公开模块。还可将记录留在状态所属模块，按字段连接，注意[原端口兼容性与调试路径](stage-92-wrappers.md)。

## 复现历史实验

[选择器](../experiments/stage92/shared_tool/examples/Select.xum.in)和[带复位寄存器](../experiments/stage92/shared_tool/examples/Capture.xum.in)都在端口列表后的模块体中写这两行。

```text
    #use demo.word[W]
    #use demo.choose
```

第一行按显式目录找到 [demo/word.xumd](../experiments/stage92/shared_tool/examples/lib/demo/word.xumd)，使用调用模块的同名正整数参数 W。第二行引入 [choose](../experiments/stage92/shared_tool/examples/lib/demo/choose.xumd)，它接收、返回 Word，无需再读 W。这两行只由实验命令处理。

```sh
cargo build --locked --release --bin xumi
src=experiments/stage92/shared_tool/examples
out=target/stage92/shared
for name in Select Capture; do
    python3 -m experiments.stage92.shared_tool "$src/$name.xum.in" \
      --library-root "$src/lib" --compiler target/release/xumi \
      -o "$out/$name.xum" || exit 1
done
target/release/xumi "$out/Select.xum" -P W=26 --emit sv
python3 -m experiments.stage92.shared_tool.origin "$out/Select.xum" 6
```

最后一条命令将生成文件第 6 行追到 choose.xumd 第 2 行和 Select.xum.in 第 5 行。这种扩展映射只能由实验入口查询，正式 `xumi_tools topology` 会报告 `E_ORIGIN`。把展开命令加上 `--check` 可逐字节核对生成文件与映射。只检查一个使用方无法保证整个文件集已更新。直接编译旧产物也不会发现片段已修改。各模块仍持有自己的局部声明，实验没有建立跨文件类型身份。

## 声明与失败边界

1. 每个键对应显式根下一个文件。点号分隔标识符。可多次传入 `--library-root`，不按目录先后消解重名，不自动搜索同目录或工作目录。模板和实际读取的片段位于映射基准 `--root` 下，默认是当前目录。多个目录可指定共同上级作为基准。根内的文件路径不经过符号链接。模块导入也收到这些库根。
2. 片段保留原始行与缩进，只能含普通 Xumi 的 `enum`、`struct`、`interface` 和 `fn`。遵守原有声明顺序。不能嵌套引入、按条件引入、在循环里引入、重定义同名声明，或注入状态和驱动。模板与片段共享 1 MiB 输入、4 MiB 输出和 65,536 步展开限额。
3. `[W]` 显式列举片段直接引用的模块参数。模板的 `#param` 仍只用于生成。相同拼写的标识符按保守规则处理，避免将字段、局部名字写成与使用方参数相同的拼写。实验写出文件前必须传入 `--compiler`。先检查生成模块，再用实际默认参数把声明组放入无调用方环境的独立模块复核。未列参数、意外依赖使用方局部类型、重名等会被拒绝。模块的其他参数特化在实际编译时检查。
4. 每个片段、模板、产物均有内容摘要。共享映射也有独立的内容校验，用于发现误改行号等问题。它不能替代对输入来源的信任。来源表记录每个生成行、声明键、片段行和引用行。编译错误会追到片段及当前调用点。任一依赖失效或被替换为指向相同内容的符号链接后不能继续用旧表查来源。编译失败时保留先前可用的文件对，禁止覆盖手工改动过的产物。Python 的底层 `expand()` 只提供内存中的展开结果，由实验 CLI 或 `build()` 写出文件。

[回归测试](../experiments/stage92/shared_tool/test_declarations.py)用 `python3 -m unittest discover -s experiments/stage92/shared_tool -t .`。原模板回归用 `python3 -m unittest discover -s experiments/stage47a -t .`。

## 迁出后的核验

迁移提交 `eb97896f` 保留第 92 阶段原始归档。[四项边界测试](../experiments/stage92/shared_tool/test_boundary.py)覆盖无效分支内的未知指令、库根中存在片段时的正式编译和仿真、旧映射防误读与防覆盖，以及只装正式工具时的普通模块导入。使用现有开发版 Rust 程序，迁移后第 92 阶段 74 项单测、6 组参数的 60 次硬件回放及[反向试验](stage-92-sharing.md#反向试验)均通过。`python3 -m experiments.stage34 --jobs 6` 覆盖 837 个测试模块、3,486 项，全部通过。
