# 工程使用原导入键的锁迁移

## 实测前判据

使用 [Lane32 和 Cordic 的二轮来源与独立预期](../../../stage80second/)各自的 std-mux、std-decode、std-both。锁定 RC2 静态包和同包标准库。另按 `c8ac4ade` 的 [prepare](../../__init__.py) 在新目录生成直改版。工程保留相同的 std.coding 导入、目录、调用、参数、激励和预期。每个组合使用自己的缓存。所有编辑限于临时副本。

- 在 RC2 上制锁。整库切换须拒绝旧锁。显式制新锁后必须重新构建，核对私有 XIndexValid 的真实接线及其来源，保留未调用的同库成员。另改私有判断，即使两个工程都不消费 valid，新锁也必须拦截。
- 还原私有文件后验证缓存命中。原库配新锁应拒绝，配旧锁应恢复旧结果。每次拒绝均覆盖默认与显式锁定、带缓存与无缓存，核对首个变化字段，拒绝后工程和缓存均须不变。
- 每个正常版本都对照热命中和无缓存重建。核验签名、IR、双 RTL、时序约束和逐样本解释结果。工程轨迹需相同，不能以工程通过判定 valid 精度。本组不测综合和性能。

## 结果和复测

[六组结果](results.json)均沿用与 [RC1](../../../stage80second/locks/rc1-lock.json) 相同的 RC2 原锁。新锁除增加私有 XIndexValid，还须更新声明、XMux 和 XOneHotDecode 三项，即使只实例化其中之一。切换和切回各六组，加私有 valid 固定为 0 的六组，四种模式共 72 次 E_LOCK。各版首次重建、热命中、干净重建、还原私有文件和切回原版均符合判据。每次各验 Lane32 的 320 项和 Cordic 的 5,245 拍。首次预检将包内示例 JSONL 算作 XDL 源文件，改为单独比较全部 XDL 文件后通过，安装仍按完整清单核对。

从仓库根使用完整 Git 历史、Python 3.11+、readelf 和 RC2 解包目录执行。锁文件与上一轮结果固定在 `20ebcc06`，CordicShift 和[无锁复测](../README.md)使用同一份冻结源文件。

```sh
set -eu
work=$(mktemp -d)
python3 -m experiments.stage80direct.projects.locks --compiler target/p83build/one/dist/kit/xdl --jobs 4 > "$work/locks.json"
cmp "$work/locks.json" experiments/stage80direct/projects/locks/results.json
python3 -m unittest experiments.stage80direct.projects.locks.test_locks
```
