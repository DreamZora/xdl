# Linux x86-64 静态程序和配套源码

用户在新的空目录解开程序包，按 [START.md](START.md) 用包内程序生成 RTL 或仿真。另一个目录解开配套材料，按 [MATERIALS.md](MATERIALS.md) 离线编译或替换 GNU C Library。程序包和材料包须在同一下载位置成对提供。

[自动运行测试、演练与标签发布](../../docs/release-checklist.md#github-actions从提交到发布) · [本地复现 Actions 的构建环境](../../.github/release-env/README.md)

## 先核对发布身份

在仓库根运行。命令只读指定 Git 修订，要求 `Cargo.toml` 与 `Cargo.lock` 中的 `xdl` 版本一致。版本更改应和锁一同提交。

```sh
python3 -B -m experiments.alpha identity HEAD
python3 -B -m experiments.alpha identity refs/tags/v0.1.0a1 --tag v0.1.0a1
python3 -B -m unittest experiments.alpha.test_identity
```

| Cargo 版本 | 唯一对应标签 | 发布通道 |
| --- | --- | --- |
| `0.1.0-alpha.1` | `v0.1.0a1` | alpha，预发行 |
| `0.1.0-beta.2` | `v0.1.0b2` | beta，预发行 |
| `0.1.0-rc.3` | `v0.1.0-rc.3` | rc，预发行 |
| `0.1.0` | `v0.1.0` | stable，正式发行 |

数字为无前导零的非负十进制整数。传入 `--tag` 时，标签必须与推导结果完全一致。输出的 `commit` 是标签解引用后的源码提交；`kit` 和 `materials` 是两份归档名。仅 `stable` 的 `prerelease` 为 `false`。两个包内的说明、清单、执行检查与下载复核共用该身份。

## 重建冻结版

使用发布标签的程序、库根和打包脚本。复现发布物时，从仓库根进入独立检出目录；准备发布候选时则从待验提交的干净工作区直接构建。

```sh
work=$(mktemp -d)
git worktree add --detach "$work/alpha1" refs/tags/v0.1.0a1
cd "$work/alpha1"
```

`de0d78c8` 是未发布的 39 组件本地候选。若需复验该历史输入，按原提交检出，不要用本版验收器。

## 构建与核对范围

- 从完整 Git 修订读出编译输入、默认特性、[三份许可文件](../../docs/release-checklist.md#当前许可核对)、55 份正式库源码、清单和示例。只收录 14 个标准库工程与 Blink；不引入试用库、ORC、Python 运行时或器件工具。
- 使用 [ThinLTO 静态构建脚本](build.sh)，从 Cargo 锁生成可随包离线使用的依赖目录，在空的 Cargo 主目录执行构建。以 Linux x86-64 的实际构建图选择告知文件，另核对仅出现在锁中的其他平台源码。沿用[链接记录器](../release_bom/capture.py)，保存 Rust 对象、库、启动对象、系统包版本和源材料。
- 验收须从两个全新目录独立构建，两份归档各自逐字节相同。再签收解包程序、标准库与真实链接材料。校验依据来自独立可信记录，不使用下载物自述代替。

## 从仓库根准备四件附件

构建端需要包含历史提交的完整 Git 检出、Linux x86-64、Python 3.11+、Rust 1.99.0、离线 Cargo 缓存、Rust 运行库文档、GCC、LLD、glibc 开发包、bubblewrap、strace、Icarus 12 与 Yosys 0.52。按[已冻结的清单](../release_bom/__init__.py)准备 Ubuntu `glibc 2.43-2ubuntu2.9` 的四份源码材料。设置 `sources` 为这四份文件所在目录。

```sh
rev=$(git rev-parse HEAD)
out=$(mktemp -d)
python3 -B -m experiments.alpha build "$rev" "$out/release" --glibc "$sources"
ls "$out/release/assets"
```

- `kit/` 是实际解包的单文件程序和工程。空环境、断网、无 Python、无仓库挂载，核对版本、Blink 除不尽和恢复、目录签名、库根错误、所有 40 项正式调用、129/512 位载荷及错误恢复。`exec.log` 记录隔离命令；Icarus 和 Yosys 在宿主对照实际输出的双 RTL、两级 RTLIL 和综合后行为。
- 配套源码归档与程序包共同核验。使用[重链接检验](../release_bom/replay.py)分别从系统原库、指定目录中的同版库副本重链接，核对实际贡献的输入段、程序字节、1 Hz Blink 的 5 次采样和对象替换拒绝。
- 仅当以上检查通过后才产生 `assets/`，内含程序包、配套材料包、`verification.json` 及 `SHA256SUMS`。构建工具不发布、不打标签。配套源码的重建命令见 [MATERIALS.md](MATERIALS.md)。

## 核对下载物

分别保留受信源码提交 ID 和独立取到的 `SHA256SUMS`（例如上述本地验收目录中的原件）。不要用下载目录内的校验表作为信任依据。设 `download` 为重新下载的四件附件所在目录。

```sh
python3 -B -m experiments.alpha verify "$rev" "$out/release/assets/SHA256SUMS" "$download"
```

`verification.json`、`release.json` 与 `inventory.json` 中的 `rights` 均只标记 XDL 自有材料。校验器同时核对版本、标签、对应修订与 `tdm-reservation: 1`。此命令不执行附件内代码。除比对外部校验表外，还用指定 Git 修订逐份核对工程、源码与许可文件，检查锁、目录、构建身份、清单、依赖与链接对象。可在信任核对后，把下载的程序包解到另一空目录，按 [START.md](START.md) 运行 Blink。
