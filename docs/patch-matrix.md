# XDL 1.0.1 源码构建与六配置验收

## 1.0.1 复验

发行修订为 `1957cad31394064f90c2968fe8abe0d636b05ca2d76ca396f3c9989ef9bdbd69`。前一修订 `d01722c3` 的 V1 短回复在写入行尾前先刷新，拆成了两次系统写入。[先前的 3,078 次结果](../experiments/patch_matrix/pre_flush/results.json)和[完整记录](../experiments/patch_matrix/pre_flush/details.json.gz)另存。调整后在两份干净检出复用各自的依赖与未变的库缓存，重新构建并比对普通默认版和 LLVM 版。六配置分别执行全部测试，先前运行不计入下表。工具链为 `rustc 1.99.0 (b940084d7 2026-09-28)`，JIT 使用 LLVM 21 共享库。

| 配置 | 常规通过 | 单独长测通过 | Clippy |
| --- | ---: | ---: | --- |
| default | 505 | 10 | 通过 |
| legacy | 461 | 10 | 通过 |
| forward | 505 | 10 | 通过 |
| word | 505 | 10 | 通过 |
| combined | 524 | 10 | 通过 |
| jit | 524 | 10 | 通过 |

六种配置合计 3,084 次，通过数按配置累加。每组比 1.0.0 新增六项，覆盖会话轨迹编码、借用与持有快照混合、时序错误与重新绑定、删除最后一个声明、共享图及状态隔离，以及短回复的行尾写入。最后一项要求成功和错误回复都能与行尾一起送达。对照前一修订，各配置只增加这一项，其余测试名及重复次数、别名、长测和综合输出均一致。

[逐配置结果](../experiments/patch_matrix/results.json)绑定[完整用例名及输出记录](../experiments/patch_matrix/details.json.gz)。另有九个旧特性别名共 53 次测试通过。第 5 阶段的 52 条结果与首次发行一致。扩充集对 Verilog 和 SystemVerilog 各核对 36 个配置的 3,746 个向量、190 个嵌套样本和 38 个组合位宽样本。默认与兼容乘法器对所有 65,536 组 8 位输入的完整输出逐字节一致。

## 适用范围

沿用[六种构建与别名](../experiments/stage51/rebuild.sh)中的编译选项、`--all-targets`、Clippy 警告即错误、存储向量导出和十项单线程长测。每种构建使用单独的 Cargo 目录。全部执行 `--locked`，保留 `cargo fmt --all -- --check`。兼容别名单独用禁用默认特性的测试二进制核对，按别名区分。旧试用包的构建步骤停在 1.0.0 历史修订，新版静态包由[专门入口](../experiments/patchkit/)构建。Python 完整测试和静态包不计入本表。

[上一版原始清单](../experiments/patch_matrix/previous.json.gz)取自冻结源 `3739ef93` 的常规和别名测试名、[第五阶段](stage-5.md)的全部 52 条结果。测试名按出现次数比较，允许增加用例。保留第 5 阶段全部输入、输出摘要、综合单元、位置、诊断及故障首差，删除随负载波动的 `compile_ms`。原版完整计数见[1.0.0 矩阵](../experiments/release/matrix.json)。正式复验命令还覆盖扩充向量，以及默认乘法器与兼容写法的 65,536 组输入。

## 从仓库根复测

使用完整 Git 历史和与发行相同的 Rust 1.99.0、LLVM 21、Python 3.14、Icarus、Yosys 及离线 Cargo 依赖。先执行 `python3 -m unittest experiments.patch_matrix.test_matrix` 验证检查器会拦截同数量的用例替换、别名缺失、少跑长测及综合结果变化。复验时给 `rev` 赋值为正式源码的完整提交编号。下面从干净检出重新编译，`work` 须未创建，且不能与独立计时同时执行。

```sh
set -eu
work=$(mktemp -d)/patch-rebuild
mkdir "$work"
git clone --local --no-hardlinks --quiet . "$work/source"
git -C "$work/source" checkout --quiet --detach "$rev"
(
    cd "$work/source"
    python3 -m experiments.patch_matrix --run "$work/log" --cache "$work/cache" --jobs 4 --revision "$rev"
)
```

`--jobs` 为每种配置的并行度，六种配置和别名可同时执行。编译后和验收结束时分别核验同一程序的版本与摘要。过程日志、实际程序和测试清单均留在工作目录。离线复核用 `python3 -m experiments.patch_matrix --revision "$rev"`。该命令从主分支读取归档，核对源码中版本和依赖锁，重新计算完整测试覆盖，不能代替重新执行仿真或综合。
