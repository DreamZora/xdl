# 第 185 阶段 · 预登记工程档位的传播与失效

基线 `f2976c1e` 的 [Manifest 和 Config](../../../src/commands/project/manifest.rs) 都拒绝未知字段。旧程序应在读取 [xumi.toml](xumi.toml) 时报告 `E_MANIFEST`。本题只验[九档](../../../docs/studies/fabric-profiles.md)能否按预期到达工程快照，不以计划或行为回放证明物理选择正确。

## 在同一份异或电路上区分三类错误

- **选错来源。** 原根为 `area-2`，矩阵首项 `fast` 明确指定 `timing-3`，第二项 `inherit` 必须回到工程值。余下七项依次为面积 1、3，均衡 1、2、3，时序 1、2。每项在原有显式约束下核对输入 00、01、10、11，输出必须依次为 0、1、1、0。改档不得改变 RTL、通用网表或交付拍数。常驻 V1 与命令行的生效值、来源、修订和身份应一致。
- **错用旧锁或旧选择。** 原根写一份锁，含公共值、每项显式覆盖和策略修订；依次只改 `fast`、公共值或锁里的策略修订，旧锁均应报 `E_LOCK` 并指出差异。恢复或审查后重建锁，单改 `fast` 应只改变该项身份；矩阵应报告档位变化，仍可复用前端和测试结果。撤回后恢复首稿身份。没有任何档位的工程不增加字段；只有兄弟配置声明档位，不改变原根的选择和身份。
- **无效或越权声明被忽略。** 未知方向、越级、裸数字、缺少 `opt`、重复字段、混入预算、依赖包及其命名配置试图指定档位都应在解析工程时拒绝，不发布新锁。恢复有效输入后可重新检查。

[上游反例](../../../docs/studies/pir-regressions.md)中 Yosys 0.69 的移位合并错误涉及综合改写。工程选择层不改运算、位宽或网表；本题只比较同一输入的前端产物，该算术反例须由实际改写路径另验。

## 复跑

GitHub Actions 运行 `cargo test --locked --test project_profiles --test project_matrix --test project_delivery --test native_project`。其中 [project_profiles](../../../tests/project_profiles.rs) 用临时副本注入错误。隔离验收将本目录内的 `demo.xum`、`truth.jsonl`、`xumi.toml` 和解包后的 `xumi` 复制到独立可写目录，在不含 Python 和原仓库的环境中执行：

```sh
./xumi project xumi.toml --write-lock
./xumi project xumi.toml --config fast --locked --plan
./xumi project xumi.toml --matrix --locked
```

仅将 `fast` 的 `timing-3` 改为 `timing-2`，复跑第二条应失败于 `implementation / config / fast`；撤回后重跑第二、三条。物理候选、布线、镜像及独立解码另按[主判据](../../../docs/roadmap.md#第一批并行交付)验收。
