# 44a 解析器复查

按 [next 文法](../../docs/syntax.md)和已有 [LF、CRLF 编辑规则](../../docs/stage-14-editor.md)核对以下输入。先在默认编译器记录基线，再按相同文件名、逐字节相同的 UTF-8 输入复查。

- 同一输出有两个驱动，两个驱动间插入行注释和容易混淆的行分隔符。LF、CRLF 必须在第二处报 `E_DUP`。其余情况不得静默省略第二条驱动再导出电路。
- 保留词不能作为普通引用、限定引用的第一段或普通函数名。空的等号右侧不能消耗下一句的关键字。语句中的 `read_old` 仍可用于 `port`，表达式内置函数和上下文名称保持可用。
- 非法寄存器应定位 `reg`。第二个数据域标记不能建议改成时钟周期。类型诊断列出该位置可用的类型。错序声明给出第一个需要移到其前的语句。
- 保留合法对照。含 Unicode 注释、具名域、同步 RAM、时钟周期、常量、运算、条件与层次引用的源例，IR、双 RTL、两种 RTLIL 和 netmap 对比原始字节。对所有拒绝核对错误码、行列、结束列和关键提示。不同结果不相互抵消。

## 复测

用 Python 3.11+ 在仓库根运行。完整对照还需要 Rust，保持默认特性。诊断驱动通过二进制方式写入包含裸 CR 的源文件。请避免先用会规范化换行的文本工具改写输入。

```sh
python3 -m unittest discover -s experiments/stage44a -t .
cargo build --release --locked --bin xdl
python3 -m experiments.stage44a --compiler target/release/xdl > target/44a.json
cargo test --locked --test syntax_regressions --test local_types
cargo test --locked --features experimental-local-types --test syntax_regressions --test local_types
```

[前后对照](../../docs/stage-44a.md)使用相同的默认语义。要在主线后续有其他输出变更时独立复测，按下面的方式只替换词法与解析实现。源码和构建均写入新的临时目录。

```sh
set -eu
mkdir -p target
d=$(mktemp -d "$PWD/target/syntax44a.XXXXXXXX")
git archive db05971 Cargo.lock Cargo.toml build.rs src examples stdlib | tar -x -C "$d"
cargo build --release --locked --manifest-path "$d/Cargo.toml" --target-dir "$d/old" --bin xdl
(cd "$d" && PYTHONPATH="$OLDPWD" python3 -m experiments.stage44a --compiler "$d/old/release/xdl" --baseline > before.json)
git archive d964cd2 src/syntax | tar -x -C "$d"
cargo build --release --locked --manifest-path "$d/Cargo.toml" --target-dir "$d/new" --bin xdl
(cd "$d" && PYTHONPATH="$OLDPWD" python3 -m experiments.stage44a --compiler "$d/new/release/xdl" > after.json)
```

`--baseline` 只收集旧行为。常规运行会复查拒绝位置和提示、源文件摘要和五个合法工程的 30 个输出摘要。程序本身的摘要单列，不要求不同构建环境生成相同的可执行文件。
