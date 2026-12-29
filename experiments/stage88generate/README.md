# 88d　四格式映射生成的中间存储

## 运行前登记

从 [88c 结论](../../docs/stage-88c.md#独立峰值) 出发，定位 `--emit netmap` 下一处峰值。只在 RC2 的隔离副本中试用紧凑的有序单元和导线表。保留旧 CLI 严格解码、实体文件核验、RAM 行号和 [88b 逐项核验](../stage88stream/stream.patch)。目标是将表和定义元数据分开，按 JSON 键序序列化，每次直接写出一行到输出缓冲区。成功前不打开目标文件，不触碰原有文件别名检查和错误顺序。Rust `netmap()` 和会话的 JSON 值接口保持原状。

- A、R 同为 `4332b874` 发行配置重建的 RC2，逐字节匹配实包。B 同配置，只应用 88b 加本实验补丁。先在单独的源码副本中记录三工程生成时各定义完成、序列化等边界的常驻页，诊断样本不计入峰值和正式时间。
- 沿用 [88c 功能输入和停止线](../stage88release/README.md)。先完整核对 R6c、N4b 和 R8 生成的双 RTL、两级 RTLIL、map、netmap、移动一行的旧图以及对应的正确和错误回复。另查单定义大 RAM、注释开关和 RAM 行号。拒绝错表、错误实体和错误顺序变化。预期 V1 与 Rust API 的 JSON 语义不变。
- 无插桩独立峰值固定逻辑核 2，三种顺序 ABR、BRA、RAB，各轮各命令单独用 GNU time 记录 KiB。四格式与双 RTL 分列。三工程 netmap 生成、原图、等长重排、仅过期追踪表四项峰值各低于或等于较低基线的 80%。任一命令或整套交付超过较高基线 110% 即停。整套交付包括原图核验，不把错误用例和重排相加。计算各身份的三轮最高值，另与原 88c 的隔离版分列，不作跨次提速推论。
- 时间及硬件行为独立登记，原两窗的 26 项停止条件保留。任一不符都保留原默认。不以单项内存收益代替交付结论。

## 从仓库根复测

沿用 [88c 的构建环境](../stage88release/README.md#从仓库根复测)和独立核对的 RC2 静态程序。使用完整 Git 历史和新的工作目录。先用 [88b](../stage88stream/stream.patch) 改造旧表核验，再用[本轮补丁](generate.patch)改写一次性 CLI 的生成。两份补丁均禁用模糊匹配。[构建器](build.py)将 Rust 源文件、构建参数和产物身份固定下来。另查 Linux procfs 读取权限及 CPU 2 亲和性。

```sh
set -eu
work=target/p88d-fresh
python3 -m experiments.stage88generate.build "$work" "$installed"
python3 -m experiments.stage88generate.prepare "$work"
python3 -m experiments.stage88generate.boundary "$work"
python3 -m experiments.stage88generate.probe "$work"
taskset -c 2 python3 -m experiments.stage88generate "$work"
python3 -m experiments.stage88generate.review "$work"
```

[功能复查](prepare.py)重新生成三个工程的每个文件及全部错误回执，在[验收时](review.py)按完整内容核对原 88c，不改变旧程序和旧结果。[额外用例](boundary.py)检查带双引号、反斜杠和汉字的路径，分别对照 CLI、两种会话和单定义大 RAM。[探针](probe.py)构建两份额外的静态程序，使用同一工程目录。它要读取完整的功能归档，因此不能和 `prepare` 交叠。每个定义分别记录生成后和释放临时 RTLIL 文本后的驻留页。RSS 诊断不计入独立峰值。[无插桩测量](__main__.py)复用 88c 采集器和运行顺序。测量期间请勿使用该工作目录启动其他阶段。

[结果](results/)可离线复算。脚本绑定诊断程序身份、事件序列与产物，复核每项独立峰值及回退线。表中 `emit` 与同名命令 `netmap` 或 `map` 使用同一条样本。单项输出另列，不重复计算命令次数。

```sh
python3 -m experiments.stage88generate.review
python3 -m unittest discover -s experiments/stage88generate -t .
```

完整 Rust 回归在另一份隔离源码中执行。该副本不参与峰值或正式计时。

```sh
set -eu
tree=target/p88d-check
mkdir "$tree"
git archive 4332b874 | tar -xC "$tree"
for change in experiments/stage88stream/stream.patch experiments/stage88generate/generate.patch
do
    patch -p1 -d "$tree" --fuzz=0 < "$change"
done
(
    cd "$tree"
    cargo fmt --check
    cargo clippy --offline --locked --all-targets -j4 -- -D warnings
    cargo test --offline --locked --all-targets -j4
)
```
