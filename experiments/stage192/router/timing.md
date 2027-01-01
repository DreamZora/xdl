# 在 Actions 对照布线搜索与完整交付

用[原登记的两题](README.md#两个真实工作负载)，每族一台 Ubuntu 26.04 运行器。需 Rust 1.99.0、Python 3.11+、bubblewrap、GNU time、ldd、至少两个可用逻辑核。数据根和独立工具按[无板卡器件工作流](../../../.github/targets/README.md#原生镜像的数据与解码判据)准备。令 `FAMILY` 为 `ice40` 或 `gatemate`，`DATA_ROOT` 指向含 `SOURCES` 的本族数据根。输出目录须不存在，父目录已创建。

```sh
cargo test --locked --test fabric_router --test fabric_pnr --test fabric_configuration
cargo build --locked --release --bin xumi
python3 -B -m experiments.stage192.router --xumi "$PWD/target/release/xumi" \
  --family "$FAMILY" --data-root "$DATA_ROOT" --out "$RUNNER_TEMP/evidence/router"
```

[计时入口](__main__.py)复用 [186 隔离器](../../stage186/benchmark/__main__.py)。宿主调度器单独构建 [Rust 探针](../../../tests/fabric_router_probe.rs)，探针读取刚交付的电路和原器件数据，重跑同一搜索，计时结束后用全图遍历复查配置，并逐字节核对布局和镜像。生产环境只挂载程序与运行库、只读输入、全新输出和直接计时工具。独立复算不计入生产。

- `environment.json` 记录修订、程序、器件来源、工具链及每窗可用的两核。两窗各九轮，每轮交错执行五个独立副本。A、R 为 `negotiated`，B、S 为单线程 `branch`，P 为双线程 `branch`。增加同版副本 S 是为了给串行与并行的对照单独估计噪声。第二窗反向轮换；每个种子 1、7、41 在各窗各出现三轮。
- `rows.jsonl` 顺序记录每轮的搜索与整程原值，失败时保留首差。共 90 个隔离交付进程及对应的独立探针。`wall_ns` 计到完整交付退出；沙箱里的 GNU time 直接量产出进程的 `cpu_ns` 和 `peak_kib`。探针的 `indexed_route_ns` 为已建索引的布局布线，含失败重试；`pnr_ns` 加上新建索引。`work` 是支路方案实际搜索量。常驻请求和热编辑未测。
- `summary.json` 的 `branch`、`parallel`、`combined` 分别比较 B 对 A/R、P 对 B/S、P 对 A/R。每组 `arms` 说明 [186 汇总器](../../stage186/benchmark/summary.py)的两个基线副本和一个候选分别来自哪个程序。以两窗均超过同版波动及 5%、分层重采样节省区间下界为正且 P95 不升筛查搜索时间；完整交付和内存另看。基线约束、时序覆盖及行为未复验前不能据此认定提速。

## 用实际字节复查两种算法

`products/<solver>/<seed>` 保存每一算法、种子的首份成功交付；后续同算法同种子的布局、镜像、时序及搜索量均须一致。器件、引脚、网表和硬件资源在两个算法间也须一致。采用原生复验的独立 IceStorm 或 Peppercorn 工具、仿真模型及 Icarus，另在宿主运行：

```sh
python3 -B -m experiments.stage192.router.replay --family "$FAMILY" \
  --data-root "$DATA_ROOT" --run "$RUNNER_TEMP/evidence/router" \
  --out "$RUNNER_TEMP/evidence/router-replay"
```

[独立回放](replay.py)逐份从六个镜像解码。按[双路计数](../../stage175/native/check.py)核对 1,043 个引脚观察点，或按[掩码 RAM](../../stage181/native/check.py)核对 4,125 个样本和存储原语内的写入。解码后另对照配置、占用和物理位置；按[实际路径](../../fabric/audit_timing.py)复算时延、覆盖和同域余量。`checks.json` 记录复核结果；缺弧、负裕量和未签核状态逐项保留。板卡未测。
