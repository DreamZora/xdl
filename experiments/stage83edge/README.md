# 83　映射解析和首错的差分检查

从仓库根在 Linux UTF-8 环境运行。复测与离线检查都从本地 Git 读取 79c 的 Blink（`164811ae`）和本轮的 Adder（`4fdcee75`）。先指定优化前的 release 程序做一次自对照，再指定待测程序。每次写新文件。运行期间不要替换这两份程序。

```sh
set -eu
work=$(mktemp -d)
python3 -m experiments.stage83edge --base "$base" --trial "$base" --out "$work/self.json"
python3 -m experiments.stage83edge --base "$base" --trial "$trial" --out "$work/trial.json"
```

基线源码为 `4fdcee75`，在同一工具链用 `cargo build --locked --release --bin xdl` 构建。运行器将两份小工程分别放入临时目录中的固定文件名，清空子进程环境，检查程序执行前后的 SHA-256。逐字节比较 16 份生成文件以及 176 次核验的退出状态、标准输出和标准错误。另查成功时的目标集合、失败时的首错类别及出错字段。与基线自对照的输入、选项、产物、预期和回执摘要不符也会失败。只用于功能复核，不作计时。

| 工程 | 输入 | 应通过 | 应拒绝 |
| --- | --- | ---: | ---: |
| [Blink](https://github.com/DreamZora/xumi/blob/164811ae6cbbae742a95b306e83bb3e6a7b2fc3e6dee9e52eed8567b61d7bba7/examples/blink/next.xdl) | 复用 [79c 边界检查](../stage79c/edge/README.md)，包括超宽参数、深度边界和选项冲突 | 8 | 78 |
| [Adder](https://github.com/DreamZora/xumi/blob/4fdcee75599d9a490d314efa6630b1bf31dd89eb44b84ae62788509a8b4250d5/examples/adder/next.xdl) | W=4 的 map 与 netmap，含 Unicode 路径、生成名和已有实体文件 | 7 | 44 |
| Adder | 单独检查语法、深度、NUL、重复键与冒号间空白及错误顺序 | 0 | 39 |

合法输入涵盖每一层对象逆序、空白变化、非 ASCII 字符及标点转义、真实生成键 `$xdl$c0` 的等价写法，以及关闭源码注释。另测同名转义的重复键、末尾重复键、私有数字伪装对象、`-0`、指数和大整数，核对过期引用优先于参数和其他字段。旧实现对整份 JSON 的结构检查会在早到的重复键之前报告尾部坏转义、坏数字或首键为私有 RawValue 的对象。嵌套重复键位置相对当前子树。保留这些可观察行为的差分证据不代表扩大格式支持范围。

## 复核结果

原版 `45262762` 与优化版 `cd712d7c` 的 [release 对照](results.json.gz)中，16 份生成文件均相同，176 次核验无差异，含 15 次成功和 161 次预期拒绝。首次开发版试跑曾发现超深成员的诊断列偏移，修正后增加空白和结尾分隔符的定向用例。实际包的程序身份和升级验证另查[候选验收单](../../docs/release-checklist.md)。

```sh
python3 -m unittest discover -s experiments/stage83edge -t .
gzip -dc experiments/stage83edge/results.json.gz | cmp - "$work/trial.json"
```
