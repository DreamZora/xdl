# 第 103 阶段　从私有版 1.0.1 迁移到小写组件

**先换程序，再换标准库与调用方。** [原私有版](1.0.1.md)和本地候选的 `--version` 都显示 `xdl 1.0.1`。用解包目录和签收记录区分它们。保留完整旧安装、工程和锁，在副本中操作。

1. 用新程序和旧库编译原调用。核对 `--emit sources` 的来源和 `--emit signature` 的参数与引脚，再用原激励检查结果。
2. 切换库根时对照[原调用](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/experiments/patchkit/examples/std/LimitStage.xdl)与[迁移版](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/experiments/stage103/delivery/examples/std/LimitStage.xdl)。`std.numeric` 下的 `XExtend`、`XNarrow` 改为 `extend`、`narrow`，`std.flow` 下的 `XStored` 改为 `stored`。保留原参数。只传一个标准库根，重新生成引用模块名的 RTL、测试台及映射。
3. 用工程自己的锁工具确认实际依赖后换锁。使用仓库可选工具时，先运行 `python3 -m xdl_tools project xdl.toml --compiler "$new/xdl" --write-lock`，再用 `--locked` 替换 `--write-lock` 验证。直接调用 `xdl` 不需要该工具。
4. 回退时一起恢复程序、库、调用方和旧锁，对照干净构建与原激励。仅恢复库根会与新锁冲突。

## 哪些组合可用

[迁移检查](../experiments/stage103/delivery/upgrade.py)让两个程序分别读取两版库根与两版调用方，检查全部八种组合。旧程序搭配新库时，首个拒绝可能在 `where` 上。旧解析器不支持紧接其后的 `@verified`，无需删除 `N <= W`。

| 调用方与库根 | 原程序 | 候选程序 |
| --- | --- | --- |
| 旧调用、旧根 | 10 拍一致 | 10 拍一致，原锁可用，重新构建 |
| 新调用、新根 | `E_CONSTRAINT`，`stdlib/std/narrow.xdl:5:3` | 10 拍一致，更新锁 |
| 旧调用、新根 | `E_VISIBILITY`，`LimitStage.xdl:11:22` | 同左 |
| 新调用、旧根 | `E_VISIBILITY`，`LimitStage.xdl:11:22` | 同左 |

将反压输入 `ready_out` 误接到 9 位数据线上，两份匹配的安装都在 `LimitStage.xdl:13:72` 报 `E_TYPE`，实例是 `LimitStage.slot`。关联位置从 `XStored.xdl` 跟随改名指到 `stored.xdl`。顶层签名及 10 拍轨迹一致，覆盖饱和、背压、满槽替换与复位。

**锁记录所有导入成员。** 例如 `round_even.xdl` 与 `narrow.xdl` 同属 `std.numeric`，即使这里没有例化也要锁定。升级和回退时各用默认校验、显式验锁分别跑冷构建和带缓存构建。八次错锁都返回 `E_LOCK`，首个差异是 `imports / stdlib/std/XExtend.xdl`，没有写入工程或缓存。恢复旧锁后命中原缓存，产物与干净构建一致。

## 如何独立复测

在仓库根把 `old` 和 `new` 设为各自已核验的解包目录。检查程序在临时目录创建与切换工程副本。旧版、只换编译器、完整升级、回退四次分别重放[原有 20 组参数](../experiments/patch_migration/__init__.py)，每次 178 个定向输入。比较实际引脚、时钟、复位、参数及逐拍解释结果，位置、模块名和声明约束单独处理。此处的样本只覆盖原私有版承诺的参数点。

```sh
python3 - "$old" "$new" <<'PY'
from pathlib import Path
import json, sys
from experiments.stage103.delivery.upgrade import run
print(json.dumps(run(Path(sys.argv[1]), Path(sys.argv[2])), indent=2))
PY
```
