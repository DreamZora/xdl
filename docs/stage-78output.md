# 78　禁止输出占用备选库目录

**F48 已在单次命令行输出前修复。** [交付审计](../experiments/stage78project/README.md)发现，RC1 对同一工程执行两次相同命令，第一次可成功写出 Verilog，第二次却因库搜索路径被这份文件占用而失败。受影响的是显式多根导入与 `-o` 的组合。已交付的 RC1 保持原样。在旧程序上先把产物改到另一个文件名或独立输出目录。若已生成冲突文件，先确认内容与归属，再移走该产物。不要删除库根或让工具替换已有目录。

## 最小复现

从仓库根用以下命令分别对照[候选验收](stage-76.md)中保留的 RC1 及修复后的程序。每版均在新的临时目录建立相同的输入。

```sh
probe_output() (
    exe=$(realpath "$1")
    work=$(mktemp -d)
    cd "$work" || exit 1
    mkdir -p plain/scope obj
    cat > Top.xum <<'EOF'
import scope.io as Gate
module Top(in d: bit, out y: bit) {
    inst u = Gate.Word(d = d)
    drive y = u.y
}
EOF
    echo 'module Word(in d: bit, out y: bit) {drive y=d}' > plain/scope/Word.xum
    echo 'library Manual {export Word from "Word.xum"}' > plain/scope/io.xum
    echo "$work"
    for i in 1 2; do
        status=0
        "$exe" Top.xum --library-root plain --library-root obj --emit v -o obj/scope || status=$?
        echo "$i $status"
    done
)
# 原 RC1 在对应检出中用 .xdl 文件演示；这里验证当前版本。
probe_output target/p78output/release/xumi
```

| 程序 | 首次 | 再次 | 目录变化 |
| --- | --- | --- | --- |
| RC1，`ef9672ee`（原文件后缀 `.xdl`） | 0 | 1，`Top.xdl:1:8: E_IO`，`obj/scope/io.xdl: Not a directory` | 已写出普通文件 `obj/scope` |
| 修复，`de16b684` | 1 | 1，同一拒绝 | 保持 `obj` 为空 |

新诊断为 `output obj/scope would block library candidate obj/scope/io.xum`。两版的安全替代路径均为 `-o obj/scope.out`。精确绑定 `--library scope.io=plain/scope/io.xum` 时该键不探测目录，因而原输出也可重复执行。仅在确实要固定该库身份时使用精确绑定。

## 修复边界

[导入解析](../src/session/libraries.rs)原本就保留每个逻辑键实际探测过的所有候选，包括未命中的路径。精确绑定会跳过对应的目录探测。传递导入则按自己的键继续解析。旧输出保护只核对未命中索引文件本身，漏掉上级目录。

[命令行驱动](../src/main.rs)现在在读完来源、实际输出之前检查每个未命中候选。普通 `-o` 不会自动创建目录，因此只需保护从根走到该候选途中遇到的首个缺失项。遇到悬空中间目录链接时继续核对实际缺失的目标。按真实父目录身份和文件名匹配，在 Unix 下使用设备号与 inode。这样既能识别不同拼写指向的同一路径，也能正确处理链接后的 `..` 实际指向另一个目录的情形。原有直接创建同名候选的诊断仍保留。

保护范围限于本次探测。没有给目录整体加写入禁令，没有改库选择次序、V1 快照、仿真语义或 RTL 生成。既有输入、包、锁和悬空输出链接的保护仍生效。检查假设本次命令执行期间没有其他进程并发替换目录或链接。

## 验证

[回归测试](../tests/library_roots.rs)先提交为 `1e16304a`。修复前原有 7 项通过，新增 3 项均失败。修复后 10 项全部通过。覆盖缺失根、直接和传递导入、父目录别名、相对与绝对链接串接、符号链接后的 `..`、邻近合法文件和精确绑定。每个拒绝用例重复两次，要求输出不存在且重新导出与原结果一致。[独立复测](../experiments/stage78project/output.py)另有五种原始失败和七组对照。五种均已提前拒绝，七组对照未变。

在 Linux x86-64 上另用最小工程实跑 12 种 `--emit`，包括 `v`、`sv`、`ir`、`rtlil`、`gates`、`netmap`、`map`、`sources`、`source-graph`、`timing`、`signature` 和带源文件的 `extension-lock`。最后一种将 [本地扩展](../examples/stage54bind/local)复制到工程内的 `ext` 并加 `--extension ext`。两版均先取得标准输出，再连续两次写冲突路径。旧版在确认失败后移走试验产物。两版接着各连续两次写合法路径，均与标准输出逐字节相同，版本间合法产物也相同。

```sh
. target/p38/env.sh
export CARGO_TARGET_DIR="$PWD/target/p78output" CARGO_BUILD_JOBS=3 RUST_TEST_THREADS=2
cargo build --release --locked --bin xumi
cargo test --locked --test library_roots
cargo test --locked --all-targets
cargo fmt --all -- --check
cargo clippy --locked --all-targets -- -D warnings
```

默认配置的全目标测试通过 484 项，0 失败。10 项原有长测或需专项输入的测试默认忽略，未计入通过。格式和 Clippy 检查通过。此次重建为本地动态程序，版本字符串未变，与静态 RC1 分列。

| 程序 | SHA-256 |
| --- | --- |
| 静态 RC1 | `3ce5676c5fca6ea6b6458741b53cf58985a843a4c4d7447a9ca09dbcdca2b32a` |
| 修复后的本地 release | `f80900b27a85405414ee22946a18decbda7a644a520cfee40e2d9e0486516096` |
