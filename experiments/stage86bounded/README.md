# 86d　受预算限制的组合依赖复用

在 RC2 `4332b874` 的隔离副本中，沿用[86c 首组的双窗、工程和全部停止线](../stage86reuse/README.md)。第三版在第一次查环前丢弃未导入项，R6c 修改叶后多算六份摘要。现在由工程保留最后一次成功的有限摘要。按实际导入的子树逐一确认，失败时不发布候选。大图和未命中的子树仍在当前遍历内完整计算，不能裁剪路径。

## 采集前约定

- 保留预算取 256 KiB 结构估算值，低于原最小常驻服务数 MiB 的一成。计入键、引脚、名字、路径容量、输入和输出索引，使用饱和算术。仅限制跨请求可留的内容，分配器和树节点另有开销。不能把估算值当作 RSS 保证。
- 复测[第三版](../stage86import/README.md)三组 32～512 路宽图、全部 43 步及错锁。每档三次轮换的最高 VmHWM 与两份原版中的较大值比较，超过 110% 停止。另查累计预算淘汰、由此缺失的子依赖、错误回复和下一次成功。参数、时钟和镜像不能沿用旧定义。
- 两套整机各连续跑两次 11 步修改，调试版按实际构造和查环记录。R6c 和 N4b 修改叶及撤销只重建两份，端口不重建，换镜像和撤销各重建一份。错误修复后再做同样修改应相同。另查晚期故障和切换顶层。完整回归与第五阶段用隔离版。
- 无插桩静态程序分别在 CPU 10 和 12 各 102 轮，和相同 RC2 的 A、R 两个进程同轮六种顺序轮换。两窗合计 24 个有效修改须全部超过 5% 与同版噪声的门槛，逐项复算 A、R 和几何均值。噪声超过 10% 记不确定。全部步骤 P95 和各进程峰值不得超过较高基线 110%。保留每个观察和首个失败，不根据结果挑选样本。只决定是否扩大试验，不改变 RC2。

## 从仓库根复测

使用 [86c 的主机与工具](../stage86reuse/README.md#从仓库根复测)。构建与计时的目标目录都应为空且不存在。先复核归档。

```sh
python3 -m experiments.stage86bounded.check
python3 -m experiments.stage86bounded.budget
python3 -m experiments.stage86bounded --check
python3 -m unittest discover -s experiments/stage86bounded -t .
python3 -m experiments.stage86rollback
```

实跑时先生成静态程序。第一组检查另建一份计数版以记录真实构造。预算检查重用该计数版，核对[回退检查](../stage86rollback/README.md)登记的三份插桩源码，另用两份静态版逐字节核对回复。计时期间避免并发回放与编译。

```sh
rc=target/p83build/one/dist/kit/xdl
work=target/bounded-static
trial=$work/target/x86_64-unknown-linux-gnu/release/xdl
python3 -m experiments.stage86bounded.build "$work"
cmp "$work/build.json" experiments/stage86bounded/build.json
python3 -m experiments.stage86bounded.check --compiler "$rc" --work "$work" --out target/bounded-check
python3 -m experiments.stage86bounded.budget --compiler "$rc" --candidate "$trial" \
  --probe target/bounded-check/probe/target/debug/xdl --out target/bounded-budget.json.gz
cmp target/bounded-budget.json.gz experiments/stage86bounded/budget.json.gz
python3 -m experiments.stage5 --compiler "$trial" --json target/bounded-stage5.json
python3 -m experiments.stage5.check_extra --compiler "$trial"
python3 -m experiments.stage86bounded --compiler "$rc" --work "$work" --out target/bounded-pairs
python3 -m experiments.stage86bounded --check target/bounded-pairs
```

归档中的内存与时间必须按本次窗口分别复算。复跑不得替换原始样本。Rust 回归另从 `4332b874` 导出带测试的完整源码，在根目录用 `patch --batch --fuzz=0 -p1` 读入 `bounded.patch`，依次执行 `cargo fmt --all --check`、`cargo clippy --locked --offline --all-targets -- -D warnings`、`cargo test --locked --offline --all-targets` 和 `cargo check --locked --offline --no-default-features`。
