# 86f　晚到子树与故障回退

## 运行前约定

先复查 [86d 的 34 步](../stage86rollback/README.md)，用 RC2、86f 两份静态程序和相应的计数程序作常驻对照。两份静态程序的每一步另做全新 V1 冷建，合计 204 份。逐字节核对同模式回复、每步实际构造与查环顺序、错锁和失败更新后恢复。所有输入、冷热帧索引、锁和计数都应与 86d 归档相同。

独立增加一套晚到兄弟的连续编辑。三个版本 RC2、86d、86f 均用各自的静态程序和计数程序。计数只观察工作量，不能推导加速比。整个新序列不重启常驻进程，另对每份静态程序逐步冷建。先跑 RC2 固定全部应答，再与两份试验程序核对。

- 普通源文件的 Top 先访问 Nest 子树，Nest 内的先行引用需要检查组合环。然后 Top 才导入尾部寄存级 Gate(K=3)。先让两层都有先行引用，随后同时改两份源码，去除顶层先行引用并改变 Nest 的行为。中间只有 Nest 查环，此时 K=3 尚未出现。下一次恢复顶层先行引用时，两份试验版都只能重新构造 Nest 的摘要。若在最后一次子树查环时停止转入，K=3 会多算一次。
- 保留修改、首次失败、再次编辑、撤销和重放。分别制造内层组合环、顶层组合环和子树检查后的错误接线。检查完整路径、参数和定位，回退后继续验证沿前和沿后输出。
- 提升 Nest 为顶层再切回，切换顶层实参、默认值与显式值。把原 Gate 改由显式库导出，在两种逻辑键之间切换，核对来源与特化。每个成功回复须匹配独立逐拍模型及冷建结果，所有拒绝须与干净进程一致。逐次跟踪查环和构造符号，排除省略检查带来的假收益。

## 从仓库根复核

```sh
python3 -m experiments.stage86latef
python3 -m unittest discover -s experiments/stage86latef -t .
```

实跑需 Linux x86-64 以及三份静态程序和对应的计数程序。先按 [86d](../stage86bounded/README.md#从仓库根复测) 和 [86f](../stage86first/README.md#从仓库根复测) 构建并执行两者的 `check` 生成试验版计数程序，再用 [86d 回退入口](../stage86rollback/README.md#从仓库根复核) 里的 `compile_probe` 生成 RC2 的原版计数程序。以下沿用各自示例目录。

```sh
release=target/x86_64-unknown-linux-gnu/release/xdl
probe=target/debug/xdl
taskset -c 19-21 python3 -m experiments.stage86latef \
    --rc2 target/p83build/one/dist/kit/xdl "target/rollback-original/$probe" \
    --bounded "target/bounded-static/$release" "target/bounded-check/probe/$probe" \
    --first "target/first/$release" "target/first-check/probe/$probe"
```

每个选项先传静态程序，再传计数程序。按主机可用核调整 CPU 亲和性。调试信息含本地路径，重建时允许计数程序摘要变化，仍须同时核对每套程序的四个相关源码指纹。实跑默认与[本轮归档](late.json.gz)核对，可加 `--out target/late-fresh.json.gz` 另存新文件。原 34 步复用[历史回复正文](../stage86rollback/responses.json.gz)，其余保留新正文。完整结果见[试验记录](../../docs/stage-86latef.md)。
