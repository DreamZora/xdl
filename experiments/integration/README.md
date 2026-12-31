# 开发版联合验收

每次冻结两个实际修订。用 `git archive` 从已发布为本地候选的 RC2 与待核验的开发版分别取源码。不依赖旧试验补丁，程序、整树和工具链按[首次构建记录](build.json)和[最终配置](production.json)分别复核。需要 Linux x86-64、Rust 1.99.0、Python 3.14、完整 Git 历史、Cargo 离线依赖和 readelf。编译器不依赖 Python。使用者直接 `cargo build --release --locked` 即可得到普通开发版，无需做下列试验。

```sh
python3 -m experiments.integration.build target/integration
cmp target/integration/build.json experiments/integration/build.json
python3 -m experiments.integration.build --production target/production
cmp target/production/build.json experiments/integration/production.json
```

## 计时前约定

- 先核对[多包、撤销、硬件及长会话](projects/)、[四格式实际回放](hardware/)、[大库表与首差](replay/)和[三工程独立内存峰值](delivery/)。正式测量按编辑、混合重放、网表交付串行执行。在本机绑定逻辑 CPU 10 与 12。功能回归与正式测量错开。原始样本全部保留，历史失败记录不随此次验收改写。
- 编辑沿用[原有判据](../stage86first/README.md#计时前登记)，A、R 是 RC2 的独立进程，B 使用上面的开发版。每窗、每工程分别做 102 轮 11 步。以 24 项有效修改逐项判定，44 项 P95 和四组进程峰值不得超过两份原版较大者 10%。另对 N4b 首错的墙钟和进程 CPU 分别核对同版波动，保留同一故障在 R6c 的结果。不能用一组的收益抵消其他组的失败。
- 以真实程序和实测行为决定是否采用。发生错算、错绑、漏报、文件受损或可复现的性能回退，先修复并重新核验相关路径。同版噪声、门槛未达到及新行为回退分别记录。没有足够证据的性能结论不写成已达标，不对数字回放之外的器件时序作承诺。

编辑重新采集使用新文件，离线复核省略两个参数。其余复核方法见上面的各组说明。

```sh
python3 -m experiments.integration.edits --work target/integration --out target/integration/edits.json.gz
python3 -m experiments.integration.edits
python3 -m experiments.integration.edits --production --work target/production --out target/production/edits.json.gz
python3 -m experiments.integration.edits --production
```

## 复测范围

首次构建出现可复现的首次请求 CPU 开销。保留首轮完整记录，按[配置对比](profiles.py)选定 `opt-level = 2`、薄链接时优化和单代码生成单元。仅调整发布配置。新程序重新执行上述全部检查，沿用已有样本数、输入和原判据，不将配置探索数据计入正式结果。按[交付约定](delivery/README.md)分列超过等效区间的改善与回退。

在已有首次构建的基础上，按下列命令复查[配置探索记录](profiles.json.gz)。七个程序在三个输入上轮换起点，各 42 次，合计启动 882 个进程。每六轮保留一轮完整长请求。最后一条命令独立读取原记录，列依次为配置、工程、等待首次读取标准输入的墙钟微秒、源码请求期间的次缺页次数、首次源码请求与两行激励和长激励的进程 CPU 微秒，均取中位数。等待就绪的值包含观察开销。

```sh
python3 -m experiments.integration.profiles --work target/integration --options target/profiles --build
taskset -c 10 python3 -m experiments.integration.profiles --work target/integration --options target/profiles --out target/profiles/measurements.json.gz
python3 -m experiments.integration.profiles
```

## 一条命令复核归档

在仓库根运行 `python3 -m experiments.integration`。该命令从同一份构建记录复核工程、硬件、编辑、混合仿真和交付的原始样本，显示各自结论。归档缺失、程序被替换、输入、预期与回复不一致时中止。性能是否达标查看输出中的各个 `passed`、`risks` 和 `stops`，复算成功只能说明证据一致。此命令不启动新的计时窗口，也不代表其他修订的性能。

## 仿真与存储边界

[预解码探针](probe.py)只对已冻结开发版的副本插桩。编译和使用 Xumi 本身不需要它。先按本文开头得到 `target/production`，再运行下列命令。探针源码变化、静态程序摘要不同、观察值、沿前值、错误位置或首差之前的输出不一致都会停止。第二条命令会用原目录再跑一遍，不改归档。四套系统使用 2,048 行前缀，其余十项见[原输入](../stage74probe/README.md)。

```sh
python3 -m experiments.integration.probe target/production target/production/probe-74
python3 -m experiments.integration.probe target/production target/production/probe-74 --verify-only
```

常规 Rust 回归使用 `cargo test --locked --all-targets`，装有 LLVM 21 时另加 `--features llvm-orc` 再跑。下面导出存储输入，并补跑默认忽略的十项。层次探针在仓库根使用内置向量，只检验自身的功能。

```sh
export XUMI_STORAGE_DIR="$PWD/target/production/storage"
export XUMI_STORAGE_MCU="$PWD/target/production/storage-mcu.json"
python3 -m experiments.stage8b.storage --export "$XUMI_STORAGE_DIR"
python3 -m experiments.stage8b.mcu --export "$XUMI_STORAGE_MCU"
check_ignored_xumi_tests() {
    cargo test --locked "$@" --test expansion_limits --test hierarchy_perf \
        --test sim_expansion --test storage_mcu --test storage_vectors \
        --test timing_preflight --test timing_scale -- --ignored --test-threads=1
}
check_ignored_xumi_tests
check_ignored_xumi_tests --features llvm-orc
```
