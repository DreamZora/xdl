# 第 77 阶段构建矩阵

验收范围按[候选验收单](../../docs/release-checklist.md)执行。使用完整的干净 Git 副本，目标为 Linux x86-64。预跑可以保留每种特性的独立依赖缓存。最终候选必须重新构建 xdl 和测试目标，不能把其他修订生成的二进制带入结果。保留旧失败、首个失败字段、修复后的相同输入与独立摘要。

- 六种 release 配置为默认、关闭默认、单开 RAM 前递、单开 RTLIL 前递、显式 ORC、同时开 ORC 和两种前递。逐配置运行 all-targets 与严格 Clippy。逐名核对常规忽略的 10 项在补测中串行通过，检查真实 MCU 与存储输入均已导出。
- 按 Cargo 中所有兼容别名单独关闭默认特性后运行对应目标，必须有实际测试通过。保留两种前递配置的区别。在所有配置实测逻辑和绑定后端口坐标。关闭全积时原样例应在 `umul` 处被明确拒绝，绑定和常驻会话用临时包的显式实现继续运行。另穷举 65,536 对无符号输入核对原写法与替代实现。
- 第 34 阶段按该修订跟踪的全仓 Python 模块取清单，缺组、跳过和运行中程序摘要改变均失败。区分动态默认程序和工程包的静态程序。
- 第 5、18、51 阶段复用原有判据。三程序逐份比较输入、结果、特性和内包身份。候选静态程序与实际交付物同摘要才可计入交付检查。首轮预跑、最终候选、旧归档与其他可选环境分开报告。

## 复核

需 Linux x86-64、Git 完整历史、Rust 与 Cargo、rustfmt 和 Clippy、Python 3.12+、GNU readelf、GNU coreutils、Icarus、Yosys、LLVM 21 和供完整回归使用的工具环境。使用从对应修订可信构建的[工程包目录](../stage72/__main__.py)，保留内包、外包、交付报告和解包后的程序。下例中的 `dist` 指向该目录。工作目录必须是新路径。验收脚本取自当前仓库，构建与全仓测试使用指定提交。

```sh
python3 -m unittest discover -s experiments/stage77matrix -t .
base=$(mktemp -d)/fresh-rc
XDL_MATRIX_JOBS=3 RUST_TEST_THREADS=4 sh experiments/stage77matrix/recheck.sh ef9672ee "$dist" "$base"
```

每份配置的特性、目录和命令见[重建脚本](../stage51/rebuild.sh)。默认顺序执行，可用 `XDL_MATRIX_JOBS` 选择 1、2、3、6 个配置并发。并发只影响复测耗时，此处不采集性能结论。初次构建需要可用的 Cargo 依赖。失败保留 `rc.log` 首行所列目录下每种配置的构建、测试、长测和 Clippy 日志，两个 Python 汇总日志的首行指向各自的模块清单与分组记录。

复核已有两份运行记录时可单独执行下列命令。它会重读日志、模块清单、程序、交付物和当前 Cargo 配置，并重新运行穷举乘法。对其他修订进行开发预跑时，可以同时省略 `--installed-log` 和 `--dist`。这时没有交付包的复核记录。

```sh
python3 -m experiments.stage77matrix --repo "$base/rc-src" --cache "$base/rc-cache" \
  --log "$base/rc.log" --installed-log "$base/installed.log" --dist "$dist"
```
