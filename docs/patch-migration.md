# 从 1.0.0 迁移到 1.0.1

**先查所有省略参数的数值组件，再更换库根。** 只有下表中的 20 个显式参数组合通过了两份静态安装包的兼容回放。保留旧工程、程序、完整库、原锁及激励，在副本中修改。见[正式库合同](../experiments/patchkit/LIBRARIES.md)和[实际记录](../experiments/patch_migration/results.json)。

| 组件 | 已验证参数 | 直接沿用旧默认调用的结果 |
| --- | --- | --- |
| XStored | W=1…16 | 默认仍为 W=8 |
| XExtend | W=8 或 16，E=3 | W=8 时 E 从 8 改为 3，旧调用需要 16 位输出，新库给出 11 位 |
| XNarrow | W=9 或 13，N=8 | 默认 W 从 10 改为 9，旧调用的 10 位输入无法接入 |

两个数值组件的旧调用都在新库上报 `E_TYPE`，恢复旧版后重新通过。即便把旧默认组合写明，新库也会报 `E_CONSTRAINT`。若确实需要旧位宽，请保留原环境或独立实现并核对电路行为。直接把参数改成新默认值会改变接口。

## 核对升级与回退

- 原程序 `c9aae0c8` 加原库、补丁程序 `a6eafa8a` 加新库、切回原程序加原库，各跑 20 组参数与 178 个已知输入样本。签名只移除源码路径、位置和声明约束，比较实际参数、输入输出名称、类型、位宽、时钟域、沿和复位。每一步比较解释器完整回复及独立预期。单槽覆盖复位、受阻、同时进出、排空后的旧值及复位取消。数值组件覆盖符号、截限边界与端点。本项是定向回放，不代表穷举或物理验证。
- [LimitStage](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/experiments/patchkit/examples/std/LimitStage.xdl) 同时使用三个组件。替换同一路径下的库后，锁中导入文件从 7 个变为 5 个。原锁在新库和新锁在原库上各有四次 `E_LOCK`，覆盖常规校验、显式验锁及各自冷、热构建。失败未修改工程或缓存。核对导入与摘要后，在副本用 `python3 -m xdl_tools project xdl.toml --compiler "$new/xdl" --write-lock` 重建锁，再用 `--locked` 验证。两版顶层签名和 10 个样本相同。恢复原库、原程序和原锁后，原缓存与干净构建结果一致。
- 当前工具的 `catalog check --std` 只验证 2 个索引和 3 个公开组件。原有 42 个试用调用在原安装中全部展开，换成新正式库时 40 个报 `E_IMPORT`，仍有同名库的 `std.flow.XCutReady`、`std.numeric.XRoundEven` 报 `E_VISIBILITY`。在独立工程副本改用显式根 `--library-root experiments/stdlib`，42 个调用再次展开，逐个核对实际来源和调用者 IR。实验目录仍有 45 个导出，包括与正式库重名的三个组件。不能叠加两个库根，或从调用者接线相同推断实验实现行为兼容。

## 复测

从仓库根运行。前两条只检查归档，需要 Python 3.11+。实际双包重放使用 Linux x86-64，两变量均指向含 `xdl` 和 `release.json` 的解包目录。复测时实验库取自 1.0.1 源码修订 `1957cad3`。

```sh
python3 -m experiments.patch_migration
python3 -m unittest experiments.patch_migration.test_record
python3 -m experiments.patch_migration --run "$old" "$new"
python3 -m xdl_tools catalog check --std --compiler "$new/xdl"
python3 -m xdl_tools catalog check --catalog experiments/stdlib/catalog.toml --compiler "$new/xdl"
```
