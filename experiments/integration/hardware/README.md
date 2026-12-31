# 开发版四格式硬件验收

## 执行前约定

基线用解包的 [RC2](../../../docs/stage-83.md) 静态程序。开发版使用本次实际构建的单一静态程序。先校验源码和可执行文件，所有硬件夹具都直接接收开发版路径。两份程序只作功能与产物对照，此处不比较耗时。正式性能测量与硬件工具错开。

- 固定 [R6c 两级核竞争固件](../../r6c/hardware/)、[N4b 中断固件](../../n4b/hardware/)和 [R8 双时钟交接](../../r8/hardware/) 的输入。重新生成 SystemVerilog、Verilog-2001、字级和门级 RTLIL，综合前后分别执行共 24 条完整硬件回放。逐项比对激励、沿前沿后预期、硬件结构和引脚观察。另重跑两套系统的双 RTL 等宽错接及双时钟系统的两个外部故障，检查六个首差。
- 从空目录独立生成每工程四份实体与两张映射、硬件 IR 和 Timing IR。两程序的 24 对文件应逐字节一致并各自通过实体核验。按[已验证的原硬件合同](../../stage88equivd/)检查回放实物与独立导出的身份和源坐标。对照归档只提供判据，不替代本次回放。
- 复测[映射输出与写入失败](../../stage88equivd/edges.py)、[组合错误](../../stage88equive/matrix.py)与[紧凑行变体](../../stage88verify/rows.py)。既要拒绝所有已知错误，也要接受允许的键重排等变体，保留首错和恢复。实际程序、依赖或任一结果不符即停止验收。

## 从仓库根复测

准备 Linux、Python 3.14、GNU time、Icarus 12.0、Yosys 0.52、[工程镜像工具](../../stage74/README.md)和用于写满反例的 `/dev/full`。按[统一构建](../build.py)准备程序，令 `build` 指向包含 `A` 和 `B` 的根目录。令 `installed` 指向已解出的 RC2 程序。以下在新目录跑两组任务，依赖静态构建、完整工具链和硬件夹具。本次实测限定逻辑 CPU 14～25、27、29～31。复测允许选不同 CPU，不把这里的时间与内存用作配对性能样本。

```sh
set -eu
ulimit -s 131072
work=target/check-hardware
python3 -m experiments.integration.hardware.replay "$build" "$work"
python3 -m experiments.integration.hardware.outputs "$build" "$installed" "$work"
python3 -m experiments.integration.hardware --collect "$work" "$work/results.json.gz"
python3 -m experiments.integration.hardware "$work/results.json.gz"
```

[replay](replay.py)创建工作目录，启动四个独立夹具并保留对应日志和 JSON 结果。目录创建后即可同时运行 [outputs](outputs.py)。后者校验两份构建，比较交付文件和源定位，注入探针错接并核验[组合错误](guards.py)。归档须待两者都成功后再生成。回放中任一硬件分支失败，先保留原日志。

离线检查读取[本次归档](results.json.gz)和[实际构建身份](../build.json)。它核对硬件报告内的程序、实物、输入和首差，剔除双时钟夹具内没有配对的耗时与峰值，拒绝用以前通过的硬件报告代替新程序。文件的实际字节位置须用上述命令重新导出和检查。

```sh
python3 -m experiments.integration.hardware
python3 -m unittest discover -s experiments/integration/hardware -t .
```

## 发布配置的实物对照

保留上文的首次构建 `$build`、实包 `$installed` 和实跑目录 `$work`。按[统一构建](../build.py)另加 `--production`，将新构建根命名为 `$final`。离线证据分别沿用两个完整构建身份。重跑故障与组合核验后，检查代码和电路实物满足复用条件。若实际输出或源码不符，此命令拒绝沿用旧回放。

```sh
set -eu
ulimit -s 131072
next=target/check-hardware-release
mkdir "$next"
python3 -m experiments.integration.hardware.outputs --production "$final" "$installed" "$next"
python3 -m experiments.r8.hardware.faults \
  --compiler "$final/B/target/x86_64-unknown-linux-gnu/release/xumi" --json "$next/faults.json"
python3 -m experiments.integration.hardware.production --compare \
  "$build" "$final" "$work" "$next" "$next/production.json.gz"
python3 -m experiments.integration.hardware.production "$next/production.json.gz"
```

离线用 `python3 -m experiments.integration.hardware.production` 核对[发布配置记录](production.json.gz)和首次实跑归档。两份结果必须保留各自的程序身份。实体相同只计一次综合前后回放。
