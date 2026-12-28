# 81～82　用一份解包程序核对六份记录

依赖 Linux x86-64、完整 Git 历史、Python 3.11+、[81 离线工程](../../docs/stage-81project.md#从仓库根复测)和[系统输入](../stage74systems/README.md)所用构建与隔离工具、Yosys、Icarus。使用可信的静态程序及单独启用 ORC 的程序。本次静态程序从[第 81 阶段修订](../../docs/stage-81.md#开发包复核)解出，ORC 使用原 RC1 的 LLVM 版，只检查原生存储的受控拒绝。第 83 阶段须换用当次程序并由外层核对两个程序的来源和身份。

```sh
set -eu
work=$(mktemp -d)
python3 -m experiments.stage82 --compiler "$exe" --orc "$jit" --out "$work/accept"
python3 -m unittest discover -s experiments/stage82 -t .
```

指定一个不存在的输出目录。实际重建包括离线工程、编辑器、双钟采集两稿、配置表三组、三个系统及 RAM 的原始轨迹和注错。两套新工程按各自的完整硬件验收脚本运行。历史系统这里重放解释器，R8 采用已归档的引脚观测。发布前的系统固件与器件全套验收仍另跑。

`summary.json` 只在全部通过后写出。先核验每一份报告与传入的程序一致，包括 ORC 的身份。然后与各自的开发归档对照，允许更换程序及归档明示的时间和内存字段。其余源摘要、轨迹、诊断、引脚和成本均保留。离线单测只复算应有摘要并验证漏项等反例，不计作实际执行。
