# 81　工程、编辑器与外部构建

**单工程显式目录已贯通 CLI、常驻会话、编辑器和 Make。** 逻辑库由调用者给出根目录，精确绑定可用于解决冲突。器件包与锁独立指定，工具不按当前目录或相邻源码推测依赖。没有修改 HDL 语法。示例不要求包管理器。

1. 复制[帧校验工程](../examples/stage81/README.md)到空目录，给出静态程序路径。直接执行 `make`，改为 `make MODE=odd` 切换同名实现，再切回。两种形式的实际命令在 [Makefile](../examples/stage81/Makefile) 中。只有本次构建完成且 `build/verified` 存在时才使用结果。
2. [15 组离线复测](stage-81project.md)中 7 组成功、8 组按预期拒绝。在外部模型中故意改坏复位逻辑并重制锁后，逻辑仿真仍通过。绑定双 RTL 均在第 8 拍发现首差。切回原模型和锁后差异消失。锁能确认来源，模型行为还需独立核验。
3. [F51 修复](stage-81editor.md)使 `--project` 模式向 Rust 传递单工程 `library_roots`。两份程序分别通过真实 LSP、11 步 V1 与独立冷构建、5 步带锁修改与恢复。不能把各包的私有根合并传给全工程。多包工作区的目录可见性、外部文件监听和器件物理签核不在本阶段的通过范围。

## 开发包复核

原始静态程序取自 `de16b684`，该修订的包还带有旧掩码库。帧工程只导入自带的普通库与状态包。另从含 F47 和 F51 修复的修订 `e717aec7` 重建[本地静态包](../experiments/stage18/README.md)，验证包摘要前缀 `1223f043`、程序 `b7e186a6` 与修正库 `1544c3dc`。程序与前次字节一致，库文件与当前修正实现一致。重做上述工程与编辑器检查，全部与原始归档一致。编辑器由源码运行，未作为静态 xumi 的内建命令。该包只用于验证。

```sh
set -eu
work=$(mktemp -d)
python3 -m experiments.stage18 --revision e717aec7 --out "$work/xdl.tar.gz"
tar -xzf "$work/xdl.tar.gz" -C "$work"
cmp stdlib/trial/XMaskMerge.xdl "$work/stdlib/trial/XMaskMerge.xdl"
python3 -m experiments.stage81project --compiler "$work/xdl" --out "$work/run" --compare
cargo build --release --locked
python3 -m experiments.stage81editor --compiler target/release/xdl --compiler "$work/xdl" --check
```
