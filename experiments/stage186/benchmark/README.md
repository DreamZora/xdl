# 对照两版原生实现的固定成本

[预登记与筛查线](../../../docs/stage-186-bench.md) · [器件包与独立核验](../../../.github/targets/README.md#下载和复核原生数据)

从仓库根在同一台 Ubuntu 26.04 x86-64 Actions 运行器执行。需要完整 Git 历史、Rust 1.99.0、Python 3.11+、bubblewrap、GNU time（/usr/bin/time）、ldd 和两个可用逻辑核。宿主 Python 仅调度进程与核对证据。先走器件任务的 `data` 步骤，`DATA_ROOT` 指向含 `SOURCES` 和本族器件目录的已验证数据根，`FAMILY` 为 `ice40` 或 `gatemate`。构建、报告目录均须新建，父目录须存在。

```sh
bash experiments/stage186/benchmark/build.sh "$RUNNER_TEMP/pir186"
python3 -B -m experiments.stage186.benchmark "$RUNNER_TEMP/pir186" \
    "$FAMILY" "$DATA_ROOT" "$RUNNER_TEMP/evidence/bench"
```

`build.sh` 分别从基线和 HEAD 取出源码。两版 CLI 均用 `cargo build --locked --release --bin xumi`；同份 [Rust 探针](fabric_measure.rs) 只在临时构建树作为 example 编译。只给候选探针传入 `--cfg indexed`，调用可共享的入边索引接口。探针需要本次 CLI 刚交付的网表，不能参与生产。每轮在独立沙箱中只挂入 Xumi、计量程序及动态运行库、电路、约束、器件数据和空输出目录。计量记录通过单独文件交回宿主；只有 Xumi 生成电路、布局、报告和镜像。

## 读结果

- `environment.json` 记录修订、程序版本、工具链、器件数据来源与窗口逻辑核。`rows.jsonl` 每次执行写一行。每个新进程限时 240 秒，首错停止，保留已有行与诊断，不从残缺数据生成摘要。
- `wall_ns` 是整条隔离命令的墙钟，含沙箱和计量程序的启动。宿主验值、额外探针、独立回放另计。
- `resource_source=time:/xumi` 表示 GNU time 在隔离环境内直接对 Xumi 计量。`cpu_ns` 是其用户与系统 CPU 秒数之和换算为 ns，精度取决于 time 的原始输出；`peak_kib` 为 Xumi 峰值。核对内外退出码、CPU 非零及峰值至少容纳同时读入的两个 schema 1 文件。先前从沙箱外监控进程取得的 CPU 和峰值无效，不能混组。
- 探针的 `read_ns` 只读两个器件文件，`graph_ns` 含完整校验及建图；`pnr_ns` 含建入边索引、放置和布线。候选另列 `index_ns`、`indexed_route_ns`，旧版这两栏为 `null`。`configure_ns` 计配置生成与复查，`encode_ns` 计内存编码。以同种子的布局与镜像逐字节核对探针，再独立遍历得到全图边数 `edges` 和终点有属主的入边数 `inbound`；这些是两种遍历的应查范围，不是路由选边数 `switches`。
- [191](../../../docs/stage-191.md) 起每个新探针样本同时给出 `pack_write_ns`（编码起至完整镜像写入新文件并关闭）与 `configure_write_ns`（配置复查起至同一终点）。两者包含 `encode_ns`，后者还包含 `configure_ns`，不能相加。与 CLI 一样不执行 `fsync`。探针在该次临时目录内独占新建副本，计时后重新打开，核对与内存结果和 CLI 镜像逐字节相同。整个交付目录的发布只计入 `wall_ns`。旧记录保留原字段，不能补算或与新探针混组。
- `summary.json` 的 `screen` 按料号列每窗九对单 LUT 结果；`change` 为相对变化，负值代表缩短或减少。每窗保留三种种子各三对，逐种子有放回重采样，枚举 3⁹ 种配对组合取节省的 2.5% 和 97.5% 分位。`configure_improved` 与整程、峰值的 `investigate` 分开判断。完整运行另有 `coverage_cases`：iCE40 为 30，GateMate 为 18；每项三组各一次，分段原值在逐行记录中。诊断时可追加 `--screen-only`，这时覆盖数为零。
- `inputs/<part>/<workload>` 是实测输入，`products/<part>/<seed>/<workload>/chip` 保存首个成功交付，后续逐一核对电路、布局、镜像及约束和时序结果。交付一致性不代替[从镜像独立解码](../../../docs/stage-183.md#哪一步证明了什么)。

## HX8K 单次整机回退的复测判据

[53201740583](../../../docs/stage-186-bench.md#合并装载和寻路改动后再测--53201740583) 的 HX8K `original` 在种子 1 的单组交付比基线多等 21.47%。以 `8e6d23d3` 的采集入口和原始 `f2976c1e` 基线为准，在 iCE40 的完整测量结束后另开两窗，各对原审计稿按 1、7、41 三个种子交错九轮。复用同批两版 release 构建，另起进程，无产物复用。每窗种子 1 须分列三次原值，所有三种子按原判据计算，保留 P95。两窗中位均增加超过 5% 和同版波动才算持续退化。不凭一次尖峰或后续过线推断上次成因。新增 54 行不能混进原来的 252 行或 48 项，缺测或产物不一致均停止。

复跑不加 `--screen-only`。独立的 `audit/rows.jsonl` 与 `audit/summary.json` 使用同级 `environment.json` 的程序、运行器和数据修订。各种子第一份产物在 `audit/products/hx8k/<seed>/original/chip`，其余同种子样本须交付相同的网表、布局和镜像。
