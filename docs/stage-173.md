# 第 173 阶段：用同一份工程配置检查和交付

从仓库根调用开发版 `xumi`。只验 R8 的启动、重启和最后一帧串口时，清单已经列出 16 个子文件、2 份镜像、外置时序和测试：

```sh
p=examples/r8/system.toml
xumi project "$p" --events --summary
```

成功回执应为 `status=passed`、`events=checked=12485`、`after_values=74910`。解释器不因提前看到 done 就结束；遗漏任一行预期会拒绝。纯检查不生成 RTL，不转储完整 IR，不逐拍编码。若同时要向下游交付，直接用下列第一条代替纯检查。第二条独立重建并核对表和实际 RTL：

```sh
out=$(mktemp -d)
xumi project "$p" --events --summary --emit sv --map -o "$out/system.sv"
xumi project "$p" --events --verify-map "$out/system.sv.map.json" --verify-sv "$out/system.sv"
```

## 分清当前配置、验证状态和产物

`--config NAME` 选择一个具名配置，不指定则只用原根。[TraceTop](../examples/mapping/xumi.toml) 两个配置的左路步长均为 1，右路分别为 1 和 3。两个外置时序文件在两种配置下均生效：

```sh
p=examples/mapping/xumi.toml
xumi project "$p" --config shared --plan
xumi project "$p" --config split --summary --emit v --map -o "$out/split.v"
xumi export "$p" --config split --format v --out "$out/portable"
xumi export "$p" --config split --format v --out "$out/portable" --check
```

- `--plan` 报告 `inputs`（相对清单目录的依赖及摘要）、`design`（实际路径、实参和测试）、`absent`（未命中的库候选）、`lock` 和 `artifacts`（可请求的种类）。只解析输入与验锁，状态为 `not_run`。非标准依赖须显式声明；可重复指定 `--extension DIR`。已有锁或有包依赖时自动验锁，`--locked` 则要求锁存在。
- `identity` 标识所选配置名、有效编译输入和锁。没有生效的兄弟配置改动不改变它。它不是程序修订、仿真模式或结果证明。实际回执还要看 `status`、`engine`、`tests`、`checked` 和 `events` 或 `samples`。计数累计所有被测包，`after_values` 只计沿后输出值。无根测试时显式 `--summary` 拒绝，单独交付会标为 `not_run`。
- 编译各包时分别检查直接依赖、模块可见性及镜像权限。测试从初始状态逐个执行，成功后才交付。联合输出返回 `artifacts` 路径，只生成目标方言的表；两个目标均须不存在。写入失败会清理本次已创建的文件。固定导出按新目录发布，保留双 RTL 位置和 `manifest.json` 中的 `project` 身份与测试计数；不能另给 `-P` 等设计输入覆盖清单。按文件导出可用 `--timing FILE`。
- 独立 `--emit map` 输出双 RTL 映射，`--emit netmap` 还覆盖 RTLIL 和门级。核验时用 `--verify-map` 加所需的 `--verify-sv`、`--verify-v`、`--verify-rtlil` 或 `--verify-gates`。只核验表不能证明交付文件完好。改时序预算即使 RTL 不变也应拒绝旧表；换配置或改源行后要按新的映射定位。固定包的 `--check` 逐文件比较且不写入。

## 常驻调用与回归

[技能示例](../.agents/skills/xumi/references/project.md)给出 V1 的 `project.plan` 与 `project.summary`、编辑器选配置和令牌边界。V1 每次重新读取清单和测试，复用编译状态，不复用上次的验证结论。[Xmake 插件](../integrations/xmake/README.md#existing-xumi-projects)用同一计划选择联合输出，跟踪 RTL 和伴随表，缺一份就重建。

旧的默认完整回执、缓存、`--unit`、`--inputs`、`--matrix` 和源码入口保持各自合同。新操作一次选一个工程根，不与缓存、矩阵和写锁混用。参见[冻结的基线判据和复跑入口](../experiments/stage173/README.md)、[工程交付反例](../tests/project_delivery.rs)及[编辑器反例](../tests/editor_config.rs)。

## 双构建交付结果

[工程复验](https://github.com/DreamZora/xumi/actions/runs/53151463059)基于 `ac8472d0`。在[普通构建](../experiments/through183/evidence/53151463059/verified-default/r8.json)和[静态 ORC 构建](../experiments/through183/evidence/53151463059/verified-static-orc/r8.json)中，工程纯检查均由解释器完成，回执 287 字节。直接文件入口分别指定两种引擎。完成位之后的第 11,386 行串口错误和恢复均按预期检出。普通程序交付的 V、SV、字级及门级 RTLIL 各自通过综合前后 24,001 个观测点的外部核对。
