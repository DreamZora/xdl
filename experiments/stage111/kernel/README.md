# 拆开模型准备和两次执行

以下命令复测更名前的历史结果。请先用 `git worktree add --detach .worktrees/replay/111-kernel-7eaade15 7eaade15` 检出迁移前的脚本与输入，在该独立目录中按原修订执行。

在仓库根目录运行，指定冻结的编译器修订与尚不存在的输出目录。需离线 Cargo 依赖和 LLVM 21。构建脚本将当前目录里的探针放进该修订的独立副本，保留默认 release 优化设置，分别构建普通版和带 LLVM 的 CLI 与探针。

```sh
out="$PWD/target/stage111-run"
LLVM_CONFIG=llvm-config-21 sh experiments/stage111/kernel/build.sh 77f902d1 "$out"
```

切到样本目录执行下列命令。每个样本的 `case.json` 含 `sources` 文件名数组（顶层在前）、`params` 非负整数映射与 `events` 布尔值。每行激励含 `inputs` 和 `expect`，隐式时钟在第二拍起还须给出 `before`。此处只测输出已知的完整向量，显式事件不提供 `before`。

```sh
"$out/plain/kernel" case.json vectors.jsonl interpreter
"$out/jit/kernel" case.json vectors.jsonl interpreter
"$out/jit/kernel" case.json vectors.jsonl orc
```

ORC 仅用于支持的隐式采样；显式事件和 RAM 走解释器。每个进程只选择一个引擎，共用同一计划两次创建初态。仅当首次未命中且再次命中、两次所有输出都与独立预期一致时，才写出一行 JSON。

- `build_ns` 和 `plan_ns` 分开记录编译与创建仿真模型。文件读取另计在外。`decode_ns` 是同一份激励的 JSON 解码。
- `init_ns` 含首次生成执行计划或 JIT 编译，`reused_init_ns` 是再次创建运行状态。`prepare_ns` 仅为 ORC 在执行前一次性打包输入的时间。
- `first_ns`、`reused_ns` 是两次执行含各自原生输出采集的时间。解释器调用 [逐拍采集](../../../examples/profile_replay/common.rs)或 [显式事件槽](../../../examples/stage74.rs)，ORC 按 [批量回放](../../../examples/engine_reuse.rs)复用已打包输入。
- `first_check_ns`、`reused_check_ns` 为逐项核对输出的时间，ORC 另含把原生位型转换为共同核对格式的成本。探针不写出整条轨迹；交互等待需另测实际 CLI。
