# 56　扩展包路径核对的开销与优化

**在相同检查和输入下，Linux 深目录中的热请求耗时减少约 30%。** 两个包都从显式路径读取，三个定义全部复用。实测范围是 `--session-v1` 重复生成同一份 SystemVerilog 的完整响应，包含输入输出，不代表仿真内核速度、首次构建或硬件性能。修订 `e077fd87` 保留每次请求的路径、内容和权限核对。

## 56a 分开测量路径长度与层数

[55d](stage-55install.md#编译与仿真开销)发现扩展包请求比两个精确索引多花约 0.3 ms，两者检查内容不同。为定位额外成本，固定 55 末版 `212307ba` 的默认二进制和[两层计算工程](../experiments/stage54perf/fixture.py)。在同一个临时目录内复制相同文件，分别用 6 字节的一级目录、55 字节的一级目录及含分隔符共 55 字节的八级目录。先在同一入口内比较两种长度，再比较相同字节数的两种层数。

| 只改变一项 | 首轮耗时比 | 复测耗时比 | 解释 |
| --- | ---: | ---: | --- |
| 精确索引，一级目录由 6 变 55 字节 | 1.000 | 1.005 | 未触发筛查 |
| 精确索引，同长度增加七层 | 1.035 | 1.043 | 小幅变慢 |
| 扩展目录，一级目录由 6 变 55 字节 | 1.019 | 1.013 | 未触发筛查 |
| 扩展目录，同长度增加七层 | 1.373 | 1.369 | 两轮各 12/12 对变慢，每个请求的 `readlink` 由 83 增至 167 |

[首轮](../experiments/stage56a/main.json)和[复测](../experiments/stage56a/recheck.json)用独立进程采集文件访问次数。两份清单、九次源码打开和 34 次 `statx` 均未变化。路径层数值得优先处理，现有数据无法把全部差额归给一个系统调用。不同轮次的主机负载与进程开销会变化，不能拿 55d 的耗时直接减去本次结果。

## 56b 优化与回退

[Linux 的 openat2 说明](https://man7.org/linux/man-pages/man2/openat2.2.html)列明 `RESOLVE_NO_SYMLINKS` 约束完整路径中每一段。用 `O_PATH` 时不能同时加 `O_NOFOLLOW`，否则末端符号链接本身可能被打开。实现通过 [rustix](../Cargo.toml) 访问这一接口。本机默认 release 由 5,122,944 增至 5,123,728 字节，增加 784 字节，动态库清单不变。

- [登记文件](../src/extensions/registry.rs)时，根目录已经解析，子路径只来自受限的清单路径。对这些规范绝对路径逐项发起检查。保留普通文件、物理文件身份、文件内容和摘要检查。
- [检查来源图](../src/extensions/scope.rs)时，仅当路径原文与登记的完整绝对路径逐字节相同，才再次使用该检查。其他输入继续执行原流程，包括相对路径、别名、末尾斜线和未落盘的编辑缓冲。两次检查之间及跨请求不缓存路径结论。
- [探测](../src/extensions.rs)失败就按原流程解析路径，保留原诊断。其他平台直接用原流程，本次只实测 Linux x86-64。限制环境若直接终止进程而非返回错误，程序无法执行回退。路径检查不提供文件系统快照或沙箱保证。

### 新旧程序配对

| 入口与工作目录 | 首轮旧 → 新，µs | 复测旧 → 新，µs | 配对耗时比 |
| --- | ---: | ---: | ---: |
| 根包，一级短目录 | 245.35 → 210.21 | 244.34 → 212.06 | 0.864 / 0.862 |
| 根包，一级长目录 | 248.69 → 211.40 | 249.74 → 212.78 | 0.850 / 0.851 |
| 根包，八级长目录 | 342.47 → 240.94 | 341.71 → 239.56 | 0.705 / 0.702 |
| 精确索引，八级长目录 | 64.22 → 63.48 | 64.02 → 63.83 | 0.991 / 0.995 |

[首轮](../experiments/stage56b/main.json)、[复测](../experiments/stage56b/recheck.json)与 56a 均在 Ryzen 9 7945HX 逻辑核 8 上执行，使用 Rust 1.99.0。每组一对预热、12 对正式样本，旧版先行和新版先行各 6 次。每侧开启一个新会话，先检查首次构建与第一次复用，再计连续 8 次请求的平均响应时间。所有响应须与同进程预热时逐字节相同，各组 SV 摘要须一致。表中耗时是各侧中位数，比例取逐对耗时比的中位数。根包三组的两轮配对都比旧版快。扩展包仍有完整清单、权限和内容检查成本。

[系统调用复测](../experiments/stage56b/audit.json)沿用 [55d 探针](../experiments/stage55install/audit.json)，使用短路径与另加八层的两个目录，和 56a 的七层差值单列。每次热请求新增 10 次 `openat2`，`readlink` 从 83、179 次降至 13、29 次，读取文件的次数未减少。探针分别启动一次和两次请求的进程，取计数差，不参与配对计时。

[强制回退](../experiments/stage56b/fallback.py)逐个模拟 `ENOSYS` 和 `EPERM`。制锁、带锁物理绑定、V1 首建与复用、同长度编辑、文件链接替换和还原均逐字节对照旧程序的标准输出、错误输出和退出码。Rust 测试另查整目录重定向、硬链接、相邻根冲突、文件路径尾斜线和失败恢复。隔离环境两版都复核两层私有依赖、模型、锁与回放结果，外部两份 RTL 和网表再次通过[独立验证](stage-55eda.md)。

### 整体验收

默认和 ORC 构建的全目标 Rust 测试分别通过 470、489 项，另各显式执行 10 项默认跳过的测试，格式检查与两版 Clippy 均通过。修订 `8b9e7616` 的[干净检出](../experiments/stage56b/python.json)执行 556 个 Python 模块共 2,321 项。第 5 阶段 52 项与双 RTL 额外样例通过。[联合复测](stage-55.md#55d-验收与复测)的隔离报告与 55d 相比，两个构建都仅变更程序体积和摘要。

## 复测

离线重算使用 Python 3.11+。实际重测需 Linux、strace 支持系统调用注错、Rust 和本机可用逻辑核。以下命令从仓库根运行，旧版使用自己的 Cargo.lock。按本机可用逻辑核调整 `--cpu 8`。正式对照用相同工具链构建两个程序。

```sh
set -eu
python3 -m unittest discover -s experiments/stage56a -t .
python3 -m unittest discover -s experiments/stage56b -t .
work=$(mktemp -d)
mkdir "$work/old"
git archive 212307ba Cargo.toml Cargo.lock build.rs src examples/orc_edits.rs \
  examples/orc_replay.rs examples/engine_reuse.rs | tar -xf - -C "$work/old"
(cd "$work/old" && cargo build --locked --release --bin xdl)
cargo build --locked --release --bin xumi
old="$work/old/target/release/xdl"
new=target/release/xumi
for trial in main recheck; do
    python3 -m experiments.stage56a --compiler "$old" --cpu 8 --out "$work/a-$trial.json"
done
for trial in main recheck; do
    python3 -m experiments.stage56b --old "$old" --compiler "$new" --cpu 8 --out "$work/b-$trial.json"
done
python3 -m experiments.stage55install.audit --compiler "$new" > "$work/audit.json"
python3 -m experiments.stage56b.fallback --old "$old" --compiler "$new"
```
