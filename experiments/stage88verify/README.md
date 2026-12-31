# 88e　严格解码与旧映射驻留

## 预先登记

[88d](../../docs/stage-88d.md)在三工程的生成端省掉了完整 JSON 追踪行对象，核验时的旧表仍占大量内存。这次沿用 [88d 的输入、构建配置和 GNU time 采集方式](../stage88generate/README.md)。A、R 是同一份 88d 隔离重建程序，B 在其上再改动严格读取和比较。分别核对两份静态发行配置与原 RC2 的文件、完整回复和首错，保留原 88c、88d 的结论。这里不做正式计时。

1. 先检查完整输入语法。所有对象原样核对重复键、转义、深度和数值，所有错误须保留首错与位置。只在固定追踪表路径收齐一整行后压缩其表示。整行不能匹配时保留不等，继续原有检查。防止外部数组冒充紧凑行。真实旧表、重排、错件、错图、注释、缺键、多键和未知字段均要复验。保留源、时序、镜像和参数错配的优先级。复核每条回复、输出与实体文件。
2. 在另两份独立构建中，分别读取生成的原图和严格 JSON 初验、解码、释放输入文本、核验各定义、实体检查前后的 Linux 常驻页。探针只作诊断。重排和仅换真实旧表也要经过相同检查。
3. 另用无插桩程序固定 CPU 2，ABR、BRA、RAB 共三轮 378 次单独的 GNU time 进程，每个命令取身份自己的最高 KiB。三工程的四格式原图、等长重排、仅换旧追踪表、整套交付分别要求相对较低基线的峰值至少降低 20%。任一命令或交付组超过较高基线 110% 即停。双 RTL 与生成命令单列。上轮的生成收益不计入本次比较。任何功能、首错、身份、峰值越线都停止推荐，不改默认。

## 从仓库根复测

[历史 RAM 输入](../stage88stream/ram.py)取自 [RC2 修订](../stage88release/__init__.py) `4332b874`。该版本编译器识别 `bits(D - 1)`，而[当前示例](../../examples/storage/ram.xdl)使用 `$uint_bits(D - 1)`。即使地址宽度相同，两者的源码列号也不同。录制、生成种子、离线检查与后续错件回放都用原始 422 字节；缺少该提交时须先补齐 Git 历史。要测试现行 RAM，按[存储示例](../../examples/storage/README.md)运行当前 `xdl`。

用普通账号、Linux x86-64、可读取的 procfs、Rust 1.99.0、离线 Cargo 依赖、Git 全历史、Python 3.14、GNU time、patch、readelf，另备 [74 的镜像生成工具](../stage74/README.md)。`previous` 指向[生成过 88d 功能记录](../stage88generate/README.md#从仓库根复测)的目录，包含 `controls.json.gz` 和 `systems`。在新机器上先完成 88d 的构建和 `prepare` 两步。诊断程序只读这套旧输入。无插桩两版在另一个空目录重新构建和生成所有工作文件。复测时不要让其他任务改写这两个目录。

```sh
set -eu
previous=target/p88d
work=target/p88e-fresh
taskset -c 0-3 python3 -m experiments.stage88verify.build "$work"
taskset -c 0-3 python3 -m experiments.stage88verify.prepare "$work"
taskset -c 4-7 python3 -m experiments.stage88verify.probe "$work" "$previous"
taskset -c 5 python3 -m experiments.stage88verify.rows "$work"
taskset -c 2 python3 -m experiments.stage88verify "$work"
taskset -c 3 python3 -m experiments.stage88verify.review "$work"
```

[构建器](build.py)依次在 RC2 归档上加 [88b](../stage88stream/stream.patch) 和 [88d](../stage88generate/generate.patch)，再只对 B 应用[本轮补丁](verify.patch)。[功能录制](prepare.py)沿用原测试输入和完整 CLI 诊断。[解析探针](probe.py)另建带观察点的静态程序，只核对各阶段的驻留及最终回复。[紧凑行反例](rows.py)覆盖两种目标、单元和导线、非对象伪造、转义后重复键以及多个故障并存。[峰值](__main__.py)只用无插桩程序的独立进程高水位。采集器不含正式计时，重排和故障路径不计入完整交付。

[离线验收](review.py)以 `a8400210` 中的 88d 控制和探针记录为对照，核验调用方指定目录的实际结果。后续[首错对照](../stage88equive/review.py)与[恢复检查](../stage88guard/extra.py)读取同一修订的 88e 控制、种子和逐行结果；[集成验收](../integration/hardware/guards.py)另以 `d9a65193` 的 88f 记录核对新程序实测回复。

复核时重建 91 份输入，查全部输入和首错摘要、解码路径与 378 次命令。诊断输出所用的定义顺序来自 88d，保留每次 `VmHWM` 读数的回落。峰值表的 `emit` 是 `netmap` 或 `map` 同一命令的分组名，不重复计数。

```sh
python3 -m experiments.stage88verify.review
python3 -m unittest discover -s experiments/stage88verify -t .
```

独立 Rust 回归使用完整源码树。默认测试包含两项原本在二进制中的映射解码测试，现在在库内运行。

```sh
set -eu
tree=target/p88e-check
mkdir "$tree"
git archive 4332b874 | tar -xC "$tree"
for change in experiments/stage88stream/stream.patch experiments/stage88generate/generate.patch experiments/stage88verify/verify.patch
do
    patch -p1 -d "$tree" --fuzz=0 < "$change"
done
(
    cd "$tree"
    cargo fmt --check
    taskset -c 4-7 cargo clippy --offline --locked --all-targets -j4 -- -D warnings
    taskset -c 4-7 cargo test --offline --locked --all-targets -j4
)
```
