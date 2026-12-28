# 选择和独热译码的依赖迁移

[第二轮](../../stage80select/README.md#后三轮的进入条件)另用两个小工程分别消费数据和 valid。[ColdSelect](../../stage80select/ColdSelect.xdl) 取 N×W = 2×16、4×8、4×24 和 3×2。[ColdDecode](../../stage80select/ColdDecode.xdl) 取 N = 4 和 3。前三档选择和四路译码对应实际工程，两个三路配置提供非法下标。复用第一轮的停钟寄存器注入 X 和逐位补全判据。非对称字串按最低字起数，每档穷举下标的 0、1、X。每个顶层只实例化一个试验组件。此处不测工程接线、时序或性能。

## 实测前判据

1. 按 [83 的实包凭据](../../stage83mig/results.json)核对两个静态程序、发布清单和完整库。用当前 Python 工程工具在独立目录复制各版库，在 RC1 上生成并保留原锁。只换程序，再换 RC2 标准库，均沿用旧锁。要求 std.coding 声明和全体成员不变。核对实际实例来源与参数、解释结果、签名、IR、时序约束和双 RTL。每步用共享缓存与无缓存重建对照。
2. 在 RC2 另加显式目录和导入键 checked.select。只在副本中用[对偶判断](../../stage80select/library/dual/IndexValid.xdl)替换同名私有模块。旧锁必须拒绝。显式重制锁后核对传递依赖、私有成员和未调用成员，另做干净新建。全已知输出不变。原来下标含 X 且仍可确定的 valid 必须恢复。数据、独热和仍不确定的 valid 都按位比较。
3. 对两个三路调用分别改动声明、直接调用和未调用成员、私有比较及下游 std.coding。将私有判断改回第一种等价实现也须拒绝错版。逐项核对默认和显式锁定模式的热、冷拒绝位置，原件和缓存必须保持原样。再尝试把 valid 固定为 1，显式制锁后观察非法下标的实际错值。恢复正常源码而保留错误版锁应拒绝。按正确锁切回后复核。
4. 在升级目录恢复原调用及 RC1 锁，用 RC2 复查后切回 RC1 的程序和库。原件与安装应逐件不变。首次运行和干净目录再跑须得到相同报告。错误放行、错误确定值、意外丢失已知位或不能切回均阻断本项。迁移通过不扩大 RC2 库合同。

## 结果与复测

判据 `4eb1d6b3`，执行脚本 `3a3d1f26`。[两轮结果](results.json)和两份锁逐字节相同。六档各用独立缓存。每个步骤都先按共享缓存状态构建，再验证一次热命中及一次无缓存重建。RC1 初建、更换 RC2 程序、显式迁入对偶实现各首次重建。只更换标准库、新目录重制同一锁、恢复原导入和切回原程序均命中相应历史记录。两个程序和库在前后按解包清单验明。工程工具来自当前工作树，未检验历史 Python 工具。

- [原锁](rc1-lock.json)锁住 std.coding 的声明和十个成员。RC2 的 XMaskMerge 变化不在此范围。[迁移锁](dual-lock.json)保留上述十一项，另含声明、两个公开入口和私有 IndexValid。只实例化其中一个入口也锁住另一个。两个工程的锁内容相同，调用参数独立于依赖锁。回退时保留额外目录副本，恢复原清单后不再搜索它。
- 工程内置测试只核对合法下标的 20 组已知输入。另用相同 IR 的解释器直接读取各库根，按 `--known-bits` 核对全部 48 组，含前述 20 组、2 组非法下标和 26 组含 X 的下标。以 `0,1,x` 为序从高到低枚举。原库换程序和版本后结果相同。对偶库使 20 组的 valid 从 X 变为 1，其余位保持。三路两项的 valid 依次从 `11x10xxxx` 变为 `11110x1xx`，可能越界的三项仍为 X。六档签名均未变。
- 正反向迁移各六档，加上三路两个调用各七个依赖故障，共 26 个场景。四种检查模式均在首个变化字段拒绝，共 104 次 `E_LOCK`。显式允许错误的常真判断后，合法下标仍全通过，第 5 项下标 3 的 valid 从 0 变成 1。恢复正确锁与实现后原值恢复。由此可见验锁只能保证输入身份，仍要核对非法下标。

从仓库根执行，需 Python 3.11+、readelf 及两套可信解包目录。输出目录必须尚不存在。除三份凭据外，项目、缓存和故障均在临时目录中处理。

```sh
set -eu
out=target/stage80second-locks
python3 -m experiments.stage80second.locks --old target/deliver/rc/dist/kit/xdl \
    --compiler target/p83build/one/dist/kit/xdl --out "$out"
for file in rc1-lock.json dual-lock.json results.json; do
    cmp "$out/$file" "experiments/stage80second/locks/$file"
done
python3 -m unittest experiments.stage80second.locks.test_migration
```
