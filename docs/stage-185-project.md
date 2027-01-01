# 第 185 阶段：在工程中选定、锁定和撤回实现档位

同一电路平常优先省资源，另备一个追求最短关键路径的配置时，把公共档位写在 `[implementation]`，将例外写进对应的 `[[config]]`。以下是[完整异或工程](../experiments/stage185/project/xumi.toml)的前两项：

```toml
[implementation]
opt = "area-2"

[[config]]
name = "fast"
implementation = { opt = "timing-3" }

[[config]]
name = "inherit"
```

[九档](studies/fabric-profiles.md#九档的可执行判据)使用 `area`、`balanced` 或 `timing` 加 `-1`、`-2`、`-3`。每个声明只接受一个 `opt`；搜索预算、种子和时序要求不在这个表里。依赖包及其配置不能替根工程选择策略。重复、拼错或越级均报 `E_MANIFEST`，即使出错的配置本次未选。

## 核对实际选中的档位

从仓库根运行，先在可写副本上建锁：

```sh
work=$(mktemp -d)
src=experiments/stage185/project
cp "$src/xumi.toml" "$src/demo.xum" "$src/truth.jsonl" "$work/"
p="$work/xumi.toml"
xumi project "$p" --write-lock
xumi project "$p" --locked --config fast --plan
xumi project "$p" --locked --config inherit --summary
xumi project "$p" --locked --matrix --cache "$work/cache"
```

`fast` 的计划顶层应为 `implementation.opt=timing-3`、`implementation.source=config`。未选配置或选择 `inherit` 都应为 `area-2`、`project`；`implementation.revision` 是策略修订。没有生效的档位时不增加该字段，不给旧工程默认选档。单次物理实现用同一清单和 `--config` 选择；显式 `--opt` 的生效结果看实现报告，不能用它改写工程锁。

`--plan` 只解析输入；`--summary` 应检查四行异或真值表。矩阵各项的 `comparison.changed` 应为 `false`，因为改档不改变展开的电路。要比较实际资源、时序或镜像，仍要用器件数据和引脚逐项运行 [`implement`](../.agents/skills/xumi/references/implement.md)。

## 修改、定位和恢复

- 原根的 `--write-lock` 在工程构建和测试成功后写入一份 `xumi.lock`。其中 `implementation.opt` 是公共档位，`implementation.config` 按配置名只列显式覆盖，`implementation.revision` 固定策略修订。没有对应声明就省略相应字段。建立工程锁不会逐个运行矩阵，另用 `--matrix --locked` 验证。
- 将 `fast` 改为 `timing-2`，复跑上面的计划命令，旧锁应报 `E_LOCK` 并指出 `implementation / config / fast`。若改动非预期，撤回清单即可恢复。若要采用新值，先用 `--inputs --config fast` 查看拟议锁，再审查变更，用原根重建锁并重跑计划和矩阵。
- 验锁时核对全部声明；[交付身份](stage-173.md)只纳入当前生效的档位、来源与修订。改 `fast` 后，其 `identity` 改变，原根和 `inherit` 保持原身份。矩阵的 `since_last_pass.implementation=true` 表明该项选择有变；前端产物与测试可复用，不能把它们当成已复用的物理实现。

[预登记与隔离复跑](../experiments/stage185/project/README.md) · [命令行和常驻 V1 回归](../tests/project_profiles.rs)
