# 让已核验的配置位直接进入传输，不展开再压缩

2027-01-01 · 基线 `30ade7c0`。[上一组消融](../../../docs/stage-186-recheck.md)测到 CCGM1A1 单表在导线占用分页后，配置复查仍需 2.441～2.530 ms。PIR 内部用一个字节放二值结果，编码器又把每八个字节压成一个。命令只交付最终镜像，并不需要这张中间展开表。不能为了改变分配器行为设置环境变量或用没有触碰的页数代替实际耗时。

1. 复查期间每 8 位只占一个字节，位 0 对应最低有效位。保留完整默认、显式高低、重复写、首错、全部必查入边和验证范围。以 6,166,960 位为例，值表应由 6,166,960 字节减至 770,870 字节；独立写标记仍为 770,872 字节。不能把仅有预期长度变化说成实际峰值下降。
2. `Device::configure`、`configure_indexed`、独立 `encode` 和 `encode_incremental` 都保留原来的逐位字节输入输出及坏值拒绝，原始 API 的吞吐要和 PIR 实际路径分开记录。按[上游的省零、默认开关和地址错位](../../../docs/studies/pir-regressions.md)复查全零、首末位、显式清零、末字节不满、相反写、帧范围、CRC 与实际传输覆盖。独立原路径从逐位结果编码，与全量、常驻交付逐字节对照；修改写值和撤回都要重验。
3. 两族采用相同输入的独立发布构建，基线同版 A/R 与 B 轮换。用 `pir::Mapping`、`Physical::verify` 和 `Configuration::encode` 直接测量实际配置复查至完整镜像关闭，并单列复查与编码。包含检查、数据转换和文件写入，不能从总耗时相减推算。沿用 [186 预登记筛查线](../../../docs/stage-186-bench.md)：两窗各九轮、种子 1/7/41，固定单表和 HX8K 双路计数、CCGM1A1 掩码 RAM，检查相同网表、布局和镜像。主项是配置复查到文件关闭。不得以单段收益掩盖整程、峰值、缺样或质量退化。
4. [旧消融](../recheck/README.md)依赖逐字节的 `configure.rs` 实现与探针分配顺序，原样在最后一份兼容修订重放，不移植到新实现后谎称测的是当前生产。原始四器件 `f2976c1e` 基线与 48 份覆盖仍须可运行，配对双程序、热编辑、旧检查点、实际镜像与失败恢复用现行入口。只在 Actions 运行。

## Actions 复跑与取数

使用手动 CI 的 `validation=targets`、`target_scope=186`。按[四器件原入口](../benchmark/README.md)在同一运行器上完成完整测量后，从仓库根执行：

```sh
bash experiments/stage186/packed/run.sh
```

沿用同一 `RUNNER_TEMP`、`DATA_ROOT`、`FAMILY` 和 `GITHUB_RUN_ID`。`pir186/candidate`、`evidence/bench` 须为本次运行的当前提交产物；`pir186/unpacked` 和 `evidence/packed` 须未占用。原四包对照的基线仍为 `f2976c1e`。本组复用本次 B 的独立 release CLI，从 `30ade7c0` 重新构建 A/R，分别在两棵临时源码目录用相同的 [Rust 探针](probe.rs)构建独立程序。原 CLI 不插桩，基线的两个 CLI 和两个探针各用独立副本。

- 每族两个设计，按原输入准备、种子与三臂交错顺序，共 108 次隔离交付。每份与同一运行器在 `bench/products/<part>/<seed>/<workload>/chip` 保留的三件产物逐字节比对；报告另核对器件、资源、时序及约束。每次从当次刚交付的网表和原始引脚重做协商式放置布线，布局也必须逐字节一致。收录本组原件时同时保留这些参考交付。
- `packed/rows.jsonl` 中的 `wall_ns`、`cpu_ns`、`peak_kib` 来自实际隔离 CLI。探针另外计 `configure_ns`（原生物理检查）、`encode_ns`（内存编码）、`pack_write_ns`（编码至完整镜像关闭）、`configure_write_ns`（复查至同一终点），不计文件回读、STA 或 `fsync`。探针核对内存镜像、落盘文件与 CLI 实物，再按原逐出边全扫和逐位字节接口重建同一配置并重编码，必须逐字节相同。主项不能与后两项重复相加；旧 `bench/rows.jsonl` 的同名探针字段仍表示原逐位 API，不与本组混算。
- `packed/environment.json` 记录修订、程序、窗口和输入来源。`packed/summary.json` 按设计列两个窗口的分位数、同版波动与配对区间。`delivery_improved` 只表示复查至文件关闭是否通过两窗筛查，`investigate` 另列跨窗同时超过波动与 5% 的整程或峰值退化。首错或超时保留原行并退出，不从残缺数据判胜。本组不测常驻、热编辑、实板或厂家工具。
