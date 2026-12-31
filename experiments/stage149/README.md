# 同一访问合同下如何选择存储实现

基线 `18f0c1b2`。原命令 `xumi memory generate` 直接按指定策略生成表。新命令先对同一批地址、数据和掩码比较不同调度，再让调用方显式选定实现和锁。拒绝不相容的合同，拒绝过期、残缺或被手改的交付物，不能因一个表格写着“有硬宏”而认定模型通过。

## 验收判据

- 从单写单读开始，改变读者数验证复制，再切双写比较轮询、不同银行同时写和逐粒度归属表。独立表先采旧数据，再更新获准的位。查越界、掩码空、读保持和复位保持。一个双请求批次未被授权的写，按低端在先逐笔重发，关闭重试拍的读者。
- [负载](device/)在生成器冻结前登记。同样 42 批、56 笔写。只改写地址，稀疏时并行要少等，密集碰撞时轮询要少等。HX8K 上核对实际落地的写沿、数据和使能，以及 RAM 和 LC。不能用最后读值代替写沿检查。
- 共享地址的外部双写硬宏不能替代独立地址表。恢复兼容的合同、真正执行扩展包和独立的用户激励后才能入围。检查无模型、错误初始化、无授权、错掩码和锁定后的变化。综合和模型执行不代表时序通过。

## 直接选择与复验

从仓库根运行；`memory select` 中的 `--requests` 指向独立输入，每行给一批逻辑请求，不需要 Python 或外部 EDA。先看两个负载的 `fastest_on_trace`，只有显式给定策略时才会生成文件。各项限制及资源口径见[选择说明](../../docs/stage-149.md)。

```sh
x=target/release/xumi
d=experiments/stage149/device
work=$(mktemp -d)
"$x" memory select "$d/capture.toml" --requests "$d/sparse.jsonl"
set -- memory select "$d/capture.toml" --requests "$d/dense.jsonl"
"$x" "$@"
"$x" "$@" --select banked --out "$work/chosen"
"$x" "$@" --select banked --out "$work/chosen" --check
"$x" memory "$work/chosen/capture.xum" --check "$work/chosen/capture.json"
```

从同一目录用宿主 Python 3.11+、Linux 用户命名空间、bubblewrap 及 readelf 核对无 Python 的程序交付。最后一条另需 Yosys、ABC、Icarus 和 vvp。将 `jit` 设为带静态 LLVM 的程序。隔离检查对比两组的全部三种策略，拒绝 45 拍上限和改动过的写入数据，恢复后再交付与回放。

```sh
python3 -m experiments.stage149 "$x"
python3 -m experiments.stage149 "$jit" --static-orc
python3 -m experiments.stage149.layouts "$jit" --static-orc --simulation-only
python3 -m experiments.stage149.layouts "$x"
```

[分银行与复制](layouts/README.md)另有单写、非二次幂和未知位对照。[HX8K 实测](device/README.md)和[双写宏](macro/README.md)列有额外的外部工具、模型和复测步骤。
