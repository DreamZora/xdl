# 第 92 阶段　让使用方共用一份声明

[两个工程](stage-92-sharing.md)里，记录、方向接口和纯函数都要在多个模块内出现。重复写容易漏改。尤其是函数体更改可以完全不动签名。实测把区间改成两端闭合，只改监测端、漏改地址端时，编译照常成功，3 位的 4,096 组输入里有 288 组结果错误。

## 在哪一层解决

- 要复用一个有端口的硬件单元，用原生 [library 和 import](logical-libraries.md)。把记录拆成端口或合并到一个模块也能减少重复，但[对照工程](stage-92-wrappers.md)需要调整旧调用或内部调试路径。
- 要保持现有模块边界、共用声明文本，用可选的 [xdl_tools expand](../xdl_tools/expand/__main__.py)。构建工具按显式根读片段，写普通 XDL 与来源表。原来的 Rust 编译器同时检查模块和声明。寄存器、时钟和物理实现仍由模块定义。没有在解释器加入运行时查找。
- 要让原生 `.xdl` 直接引用另一库的类型或函数，仍需公共前端支持。工具展开后各模块保留各自的局部声明，无法表示跨文件的唯一类型身份。直接编译上次生成的旧文件也无法发现片段已修改。这个差距决定了原生导入需要单独验证。

## 最小用法

[选择器](../examples/shared/Select.xdl.in)和[带复位寄存器](../examples/shared/Capture.xdl.in)都在端口列表后的模块体中写这两行。

```text
    #use demo.word[W]
    #use demo.choose
```

第一行按显式目录找到 [demo/word.xdld](../examples/shared/lib/demo/word.xdld)，使用调用模块的同名正整数参数 W。第二行引入 [choose](../examples/shared/lib/demo/choose.xdld)，它接收、返回 Word，无需再读 W。用法是构建模板约定，不能在普通 `.xdl` 里直接写这两行。

```sh
cargo build --locked --release --bin xdl
for name in Select Capture; do
    python3 -m xdl_tools expand examples/shared/$name.xdl.in \
      --library-root examples/shared/lib --compiler target/release/xdl \
      -o target/shared/$name.xdl || exit 1
done
target/release/xdl target/shared/Select.xdl -P W=26 --emit sv
python3 -m xdl_tools topology target/shared/Select.xdl 6
```

第 6 行可追到 choose.xdld 第 2 行和 Select.xdl.in 第 5 行。普通消费者和层次工程可直接读生成的 XDL。把上面的展开命令加上 `--check` 就会逐字节核对生成文件与映射，任何一个不一致均需重新展开。工程构建应检查每个消费者，等所有步骤成功后统一发布。一个文件的检查无法保证整个文件集原子更新。

## 声明与失败边界

1. 每个键对应显式根下一个文件。点号分隔标识符。可多次传入 `--library-root`，不按目录先后消解重名，不自动搜索同目录或工作目录。模板和实际读取的片段位于映射基准 `--root` 下，默认是当前目录。多个目录可指定共同上级作为基准。根内的文件路径不经过符号链接。模块导入也收到这些库根。
2. 片段保留原始行与缩进，只能含普通 XDL 的 `enum`、`struct`、`interface` 和 `fn`。遵守原有声明顺序。不能嵌套引入、按条件引入、在循环里引入、重定义同名声明，或注入状态和驱动。模板与片段共享 1 MiB 输入、4 MiB 输出和 65,536 步展开限额。
3. `[W]` 显式列举片段直接引用的模块参数。模板的 `#param` 仍只用于生成。相同拼写的标识符按保守规则处理，避免将字段、局部名字写成与使用方参数相同的拼写。发布前必须传入 `--compiler`。先检查生成模块，再用实际默认参数把声明组放入无调用方环境的独立模块复核。未列参数、意外依赖使用方局部类型、重名等会被拒绝。模块的其他参数特化在实际编译时检查。
4. 每个片段、模板、产物均有内容摘要。共享映射也有独立的内容校验，用于发现误改行号等问题。它不能替代对输入来源的信任。来源表记录每个生成行、声明键、片段行和引用行。编译错误会追到片段及当前调用点。任一依赖失效或被替换为指向相同内容的符号链接后不能继续用旧表查来源。编译失败时保留先前可用的文件对，禁止覆盖手工改动过的产物。Python 的底层 `expand()` 只提供内存中的展开结果，发布走 CLI 或 `build()`。

[回归测试](../experiments/stage92/shared_tool/test_declarations.py)用 `python3 -m unittest discover -s experiments/stage92/shared_tool -t .`。原模板回归用 `python3 -m unittest discover -s experiments/stage47a -t .`。

## 原生支持的判断标准

以现有 `library`、`export`、`import` 和库别名为起点。由同一个 Rust 前端统一解析来源、可见性和特化，再交给当前 IR、输出器和执行引擎。先比较同名不同来源、同布局不同库、参数绑定、私有成员泄漏、重导出、循环、同根内容变更，以及只改函数体时的锁与增量失效。保留当前两组工程作为基准，另外需要保留工程和独立修改。没有验证前不将模板键、片段扩展名或 `#use` 固化为语言约定。
