# 原生模型与端点覆盖复测

在仓库根运行。仅检查合同时，Rust 集成测试用同一条线路接两个下降沿捕获脚，检查漏脚、反沿、错误频率、错误驱动、重复端点、陈旧凭据与恢复：

```sh
cargo test --locked --test native_coverage
```

真实布线复测沿用[四份合同和独立预期](../../stage52coverage/README.md)。Linux x86-64 宿主需 Bash、jq、bwrap、GNU coreutils、awk、Yosys 0.52、Icarus 12.0（Debian 的 `lib/x86_64-linux-gnu/ivl` 布局）和 nextpnr 0.9-3 的 ice40、ecp5 后端。把工具目录加入 `PATH`。若器件数据库不在 `/usr/share/nextpnr`，将 `XUMI_ICE_ROOT`、`XUMI_ECP_ROOT` 分别指向包含各自 `share/nextpnr` 的绝对路径。

```sh
cargo build --locked --release
dir=experiments/stage135timing/coverage
sh "$dir/build.sh" target/release/xumi target/coverage
bash "$dir/audit.sh" target/release/xumi target/coverage
```

`build.sh` 只在宿主生成一次输入，目录须不存在。它从 [RAM](../../stage39b/Manual.xum) 和[乘法器](../../stage51timing/Product.xum)生成 SV、RTLIL，分别做真实映射、布线并留存构建凭据。宿主的 nextpnr 可能链接 Python 库，不作为隔离环境中的依赖。

`audit.sh` 可复用上述输入验证另一份二进制。宿主用 Git 从第 135 阶段引入核验脚本的修订 `fb5c5890` 读取[第 52 阶段的四组预期](https://github.com/DreamZora/xumi/blob/fb5c58907d8a514e14e3c75c999bb85de44896bfa8d0cb5a5bf4947d38098ecd/experiments/stage52coverage/results.json)。本地须有该修订；若报 `cannot read archived input`，补齐 Git 历史后重试。当前工作树中的同名报告不参与比较。

每次隔离运行只读入 xumi、合同、网表、报告、凭据、模型和外部展开所需的 Icarus、Yosys 及其运行库，断网并清空环境。工具安装路径可能写入源码属性，因此宿主 jq 按本次构建凭据核对 `inputs`，其余覆盖结果必须与归档一致。脚本检查缺输入、漏路径、交换报告、未展开、未绑定和恢复，最后打印[四组时序和模型结果](../../../docs/stage-135-coverage.md#布线实测)。
