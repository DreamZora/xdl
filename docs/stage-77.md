# XDL 1.0.0-rc.1 本地候选

**受测源码为 `ef9672ee2ea4bc830055faf1f48d13fc9f275b70bc3a4a0076bc79f4e9865007`。** 后续提交补充重跑工具和实际结果。用该修订重建交付物，用带有验收记录的工作树运行检查。目标为 Linux x86-64，保留单个静态程序。未打标签，未上传二进制，未发布稳定版。

## 本机使用

在本次工作区，交付物位于 `target/deliver/rc/dist/`。从 Git 取得的是源代码和验收记录，归档在本地从源码构建。首次使用时按下例在仓库根解到空目录。已有归档时直接从校验开始。

```sh
set -eu
rev=ef9672ee2ea4bc830055faf1f48d13fc9f275b70bc3a4a0076bc79f4e9865007
work=$(mktemp -d)
sh experiments/stage77/check.sh build "$work/rc" "$rev"
file="$work/rc/dist/xdl-linux-x86_64.tar.gz"
printf '%s  %s\n' f6b23ced0a4b92ebcce795ae4a98530486a2e3d0b1d59f021c083339f1322b42 "$file" | sha256sum -c -
kit=$(mktemp -d)
tar -xzf "$file" -C "$kit"
(cd "$kit" && ./xdl --version && ./xdl examples/blink/next.xdl -P CLK_HZ=6 --sim examples/blink/short.jsonl)
python3 -m xdl_tools catalog check --std --compiler "$kit/xdl"
```
包内的纯 XDL 设计与仿真无需 Python 或 LLVM。最后一行是可选的仓库工具。**包内 START.md 末段的目录检查在新源码目录需加上面的 `--compiler`**，否则会查找尚未构建的开发程序。当前[上手说明](../experiments/stage72/START.md)已更正。另见[版本变化与回退](../experiments/stage72/CHANGES.md)、[支持范围](../experiments/stage72/SUPPORT.md)和[库合同](../experiments/stage72/LIBRARIES.md)。

本机按同一工具环境独立构建两次，外包 2,318,140 字节、内包、全部 124 个展开文件和三程序交叉检查结果逐字节相同。上面摘要对应这个环境。更换工具链或系统后另记身份，不能直接沿用验收结论。

| 交付物 | SHA-256 |
| --- | --- |
| 静态 xdl | `3ce5676c5fca6ea6b6458741b53cf58985a843a4c4d7447a9ca09dbcdca2b32a` |
| 第 18 阶段格式内包 | `0e6a3e3d8674688f0f04910546d758dc0a33621fde74abac48c5dc5400aa73f0` |

[物料表](../experiments/stage77/rc1/release.json)列其余 123 个文件。[依赖](../experiments/stage77/rc1/dependencies.json)为该目标锁定构建图的第三方 crate、上游声明和锁内校验值。另有工具链与运行库。仓库缺少项目整体再分发许可，公开发布前要确定许可、第三方告知、版本和分发安排。

## 哪些结果来自这个包

[两个版本的联合记录](../experiments/stage77/rc1/unified.json)按摘要关联主程序、ORC、包、构建与 18 份报告。在干净工作树运行 `python3 -m unittest discover -s experiments/stage77 -t .` 即可离线核对这些档案。输入和复测环境见[分层入口](../experiments/stage77/README.md)。验收分组可以同时进行。脚本也提供顺序执行的入口，便于重跑并减少并发等待。

| 范围 | 结果及边界 |
| --- | --- |
| 编译器和工具 | [六配置与别名](stage-77matrix.md)共 2,884 次常规通过，逐一补测 60 次，别名 53 次，严格 Clippy 六份均通过。动态默认版与交付包各跑 644 个 Python 模块、2,639 项，无跳过。同一用例分版本计次 |
| 安装和语言 | [隔离记录](../experiments/stage77/rc1/isolation.json)每份安装 35 次调用，含 8 次预期拒绝。[三程序](../experiments/stage77/rc1/f45.json)与[十一组语言验收](stage-71.md)通过。绑定位置新增物理输出坐标，保留原逻辑输出坐标 |
| 时序和存储 | [两组设计](stage-69.md)核对 5,676 项动态观测与 60 项豁免。[五份映射](stage-70.md)核对掩码、冲突和重复写。保留旧包两例拒绝和两种外部综合差异 |
| 系统 | [MCU 九组](stage-72mcu.md)、[计算阵列 SoC](stage-72npu.md)和[双时钟 FPGA](stage-72fpga.md)均以同一候选程序重建。区分综合前后、引脚模型与适配、原生整机与位流读回。没有用 N5 历史归档代替本轮系统验收 |
| 容量 | [七组规模](stage-72scale.md)中 99 套 N4b 首次超时，原 180 秒限重跑在 169.595 秒完成 8,059 拍，100 套受控拒绝。155 套 R8 只验扫描与启动。最大执行范围和最大完整覆盖仍要分开 |
| 编辑与可读性 | [四题独立首稿](stage-73.md)全部通过，13 个配置的 12,630 个样本按版重放。保留四个能编译的故障。没有实际返工或独立真人数据 |
| 性能 | [十四组实测](stage-77perf.md)和[连续编辑](stage-74edits.md)保留高并发与重复基线。没有启用仅让规范网表变快、拖慢旧图与错图的试验。单次系统回放时长不能证明版本提速 |
| 库与升级 | [标准库](stage-75.md)按 45 个公开组件核对。只有 XStored 在已知输入、首次同步复位后、宽 1～16 时作兼容承诺。[迁移](stage-76.md)四组重跑，84 项外部任务记录通过。旧错误包保留原程序重放，新版从原始输入重新采集 |

## 超时与性能复核

- 容量测试之外，[标准库全积](stage-75.md)的 `Products_A65_B65/group` 首次运行时，外部 `vvp` 达到 150 秒时限。降低并行负载后，按原时限和原 4 个任务重跑 46h 的全部 42 组，结果均符合预期。130 位全积超出 ORC 的 128 位上限，按预期拒绝计。两次超时都保留原始失败，无法由重跑确定唯一原因。
- 正式发布前须复核[四项性能风险](stage-77perf.md)，分别是 N4b 生成和核对双 RTL、R6c 四份输出交付、R8 仿真内核和 R8 常驻 V1 会话。两轮配对变化均超出各自同版波动，换核或拆分任务后部分差异缩小，尚不能认定为稳定回退。
- [三轮编辑](stage-74edits.md)的 25,464 次回复一致。前两轮分别出现常驻改宽度和新进程首错的 P95 异常。第三轮没有重现，但同一物理核的另一线程占用 11.87%，超过预设 10%，仅作辅助证据。

## 不在承诺内的能力

- [F01～F46](feedback-rc1.md)分别列出修复、保留和限定范围。外部工具对未知读使能和直接打包流水的差异仍可复现。按[已验证路径](stage-71.md)分别用综合前逐位模型、显式映射及独立回放。历史 vvp 崩溃原因仍缺可复现证据。
- [时序覆盖](stage-68models.md)不含完整最小互连和板级签核。UP5K 带寄存器 DSP 内部延迟、ECP5 部分硬 RAM 原始模型和厂商 XDC 核验没有补齐。数字仿真、布局布线和适配后的模型不用于宣称实板验证。
