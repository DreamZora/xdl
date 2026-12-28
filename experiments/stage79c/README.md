# 79c　仅替换严格解析内部路径的试验

[79b](../../docs/stage-79b.md)测得两组核验最大的一段都是解析。试验限定在同一 `164811ae` 开发基线的独立副本。保留最外层的语法验证。常用对象、数组和标量在一次遍历中完成构造与逐层查重。如果遇到特殊数值表示、特殊键、深度界限或错误，交给原严格实现恢复原始含义和诊断。重新生成、比较、逐文件检查和其余代码均不改。试验补丁不进入默认程序。

- 用 79b 的工程、相对路径、产物和控制组。分别预热。R6c 全部四个文件与 N4b 两个文件分别核对。单逻辑核运行，按前六种次序和一次 ABR 交错，A 与 R 为基线，B 为试验版。比较原样、合法尾空白、过期选项及末尾重复键。对比程序身份、响应、首错、P50、P95、峰值和同版重复波动。P95 对七轮取最慢值。保留全部原始样本与主机负载。另对照少量输入的特殊字段、标量、嵌套和不止一种错误的优先顺序。
- 两份有效输入的逐轮 B/√(AR) 中位均低于 0.95，错误输入未超过 1.05 或同版重复波动中较大者，且无尾部或峰值异常时才值得进一步双窗口复核。性能异常与响应错配都要保留。任一错误路径改变、收益不稳定或新增显著退化即退回。诊断性窗口不能决定默认程序。严格复测仍按[第 78 阶段](../../docs/stage-78perf.md)。
## 重建与复核

离线运行 `python3 -m experiments.stage79c.report` 和 `python3 -m unittest discover -s experiments/stage79c -t .`。版本、主机和系统依赖同 [79b](../stage79b/README.md)。输入与控制组取同一份 79b 归档，需使用相同工具链和基线。P95 或峰值超过两份基线较大值的 1.05 倍时分别标记风险，P95 另取 1.05 和同版重复波动中较大者。[特殊结构和首错](edge/README.md)另行测量。

```sh
set -eu
work=$(mktemp -d)
patch="$PWD/experiments/stage79c/trial.patch"
git clone --local --no-hardlinks --no-checkout . "$work/src"
(
  cd "$work/src"
  git checkout -q --detach 164811ae6cbbae742a95b306e83bb3e6a7b2fc3e6dee9e52eed8567b61d7bba7
  unset CARGO_TARGET_DIR
  cargo build -j3 --locked --release --bin xdl
  cp target/release/xdl ../base
  git apply "$patch"
  cargo build -j3 --locked --release --bin xdl
  cp target/release/xdl ../trial
  cargo test --locked --release --test map_cli --test rtl_map --test direct_netlists
)
python3 -m experiments.stage79c --base "$work/base" --trial "$work/trial" \
    --cpu 12 --out "$work/trial.json.gz"
```
内存补测另需 GNU time。将 [79b 的构建](../stage79b/README.md)产出的 `probe` 复制到上述 `$work` 目录，与 `base` 和 `trial` 并列。运行 `python3 -m experiments.stage79c.memory --build "$work"`，核验三份程序身份，再用小进程分别启动它们。该步骤独立于归档中的进程计时。
