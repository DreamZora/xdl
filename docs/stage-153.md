# 第 153 阶段：一份工程清单核对多种硬件配置

要把两个银行的广播采样改成五个银行、每三个一组的转发链，先在根清单追加配置，单独给出这档的完整输入和预期。以下是[多银行阵列](../experiments/stage153/banks/xumi.toml)中的两档：

```toml
[[config]]
name = "default"

[[config]]
name = "irregular"
params = { N=5, D=7, S=3 }
tests = { products = "irregular.jsonl" }
```

```sh
x=target/release/xumi
app=experiments/stage153/banks/xumi.toml
"$x" project "$app" --matrix --cache target/banks
"$x" project "$app" --config irregular --inputs
"$x" project "$app" --config irregular --emit rtlil > target/banks.il
```

矩阵先按顺序验证 `default`、`irregular` 和 `stress`，再交付一份 JSON。第二项的实际子实例从 4 个变成 10 个，RAM 总位数从 256 变为 280。`mac` 可以复用，`bank$D$7` 和 `correlator` 重新展开。后两条命令分别查看所选工程输入、在检查通过后导出该档字级 RTLIL。

## 入口与边界

- 普通 `xumi project MANIFEST` 仍用[原根配置](stage-131-project.md)，不会把第一项自动当作默认值。矩阵只执行显式列出的 `[[config]]`，要同时测试原根就加一项只有 `name` 的配置。名字使用唯一标识符。
- 每个配置从根声明独立出发。`params` 按参数名覆盖；`source`、`top`、`libs` 和 `tests` 分别整体替换，不与前一项累积。路径相对声明清单。选择不同模块实现时，将整份本地文件列表放进该项的 `libs`，相应文件仍须通过原有作用域检查。
- 依赖、镜像、扩展、时序和目标共用根声明。各项按原规则重新验锁；已有锁或有依赖时，不能绕过锁更换库。用原根 `--write-lock` 建锁，配置不能重写它。如果两套实现需要互不兼容的依赖锁，就用不同的根清单。
- `--matrix` 要求每项至少一个根测试，逐拍检查完整期望。显式时钟统一加 `--events`。批量比较和 `--unit`、`--config`、`--emit`、`--inputs` 互斥。单选 `--config NAME` 时，`--inputs` 只解析输入；`--emit` 可选 `ir`、`signature`、`timing`、`sv`、`v`、`rtlil` 或 `gates`，后两种网表在选用时生成。
- 首项失败即停止，返回非零状态，标准错误中的 JSON 指明 `config` 和之前已完成的 `completed` 列表。测试首差保留单元、测试、实例、采样相位与实际值。配置失败时不写本批缓存和历史，也不输出部分通过报告。

## 怎样读报告

`xumi-matrix-v1` 的 `order` 是声明和执行顺序，`baseline` 为第一项的名字。按名字读取 `configs` 下的条目。不要把以下三种比较混在一起：

| 字段 | 比较对象 | 能回答的问题 |
| --- | --- | --- |
| `comparison` | 本配置与首配置的实际展开图 | 复用 [`xumi diff` 结构报告](stage-113.md)，查 `old/new.metrics`、`changes` 和 `warnings`。结构变化或不变都不是行为证明 |
| `from_previous`、`elaboration` | 相邻配置，同一编译进程 | 前者指出输入文件或配置字段变化，首项没有前者；后者给出实际重新展开和复用的特化 |
| `since_last_pass`、`units` | 上次完整矩阵记录和本次单元缓存 | 前者按同名配置列出输入变化。后者的 `state` 表示测试及产物重建或复用；`traces` 给出实际核对数。命中磁盘缓存后仍需构建根图用于结构比较 |

`--cache DIR` 仅选可信目录。有效配置取代原根清单整体摘要参与该档缓存键，其他档的参数修改不会导致误失效；依赖包仍按完整输入计。即使不使用磁盘缓存，矩阵内同一依赖包也只检查一次。历史说明放在该目录的 `matrix.json`，不参与命中判定。没有同路径、同名的历史记录时省略 `since_last_pass`。多个工程若都需要保留历史，应各用一个缓存目录。

## 实际验收

预登记 `011f2e43`，实现 `e181f0f1`，锁定配置迁移入口 `cba98a9c`。在 `0d09f2d4` 的普通调试程序上按[隔离步骤](../experiments/stage153/README.md)运行 10 个配置共 2,085 拍，不挂载 Python 和仓库。每项与单独干净构建比较完整单元报告，再注入故障、恢复并核对缓存与结构报告。与 `3f2e46a8` 的直接编译逐字节核对 40 份硬件产物，沿用各工程在相同产物上的综合前后回放。矩阵内使用解释器，各工程另用显式 ORC 覆盖相同的三类电路。

| 工程 | 真实回放 | 变更与首差 | 单独容量探测 |
| --- | --- | --- | --- |
| [共享计数器](../experiments/stage153/control/README.md) | 4 档，572 拍，最多 100 个子实例 | 只改外部模型的注释，仅第 4 档失效。改该模型的加法为减法，前三档仍通过，第 4 档第 5 拍计数应为 9、实为 7 | 16,384 个目标检查 5 拍，16,385 个触发静态绑定限制 |
| [多银行阵列](../experiments/stage153/banks/README.md) | 3 档，700 拍，最多 106 个子实例 | 共享乘加器误减在第 35 拍报 2,985→1,111；另改组首实例接线，同拍报 2,985→2,786 | 500 个银行实际运行 1,606 拍。9,362 个银行仅验证复位，9,363 个触发绑定限制 |
| [变长传输](../experiments/stage153/stream/README.md) | 3 档，813 拍，最多 100 个子实例 | 丢帧尾标记在第 17 拍报 31→15；原压力档取消了 102 项，末尾无积压 | 21,844 级能生成签名，21,845 级触发接口字段限制 |

外部计数器的 Xumi 模型通过矩阵并不能证明 Verilog 实现正确。另用 `xumi rtl_ip` 只替换 `control.first`，漏计步长最高位时外部实际输出为 1，旧锁拒绝替换，恢复后 94 拍通过。压力探测中的受控拒绝只证明限额保护，不能算作整机或布局布线通过。
