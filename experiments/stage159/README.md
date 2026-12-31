# 审阅同一工程的连续草稿

输入来自[双路采样器](../stage124/ports)与[两组激励](../stage156/README.md)。两个 7 位寄存器分别保留第一和第二路输入，新需求为沿后加一并按 128 回绕。第二拍接收 127 和 4，沿后必须为 0 和 5。只改共享子模块时可暂缓忙标志测试，完整回放仍须核对该项；同型改接必须同时触发该拍失配和来源拒绝。复制寄存器不会改变行为，却令 14 位预算超出一倍。

程序 `4a0af7b5` 的普通、静态 ORC 优化构建均可按[旧命令](../stage156/README.md)单次预览，但向 `--session-v1` 发下列请求会得到 `E_REQUEST: unknown field ... review`，进程退出 1：

```json
{"version":1,"top":"experiments/stage124/ports/xdl.toml","review":{"plan":"experiments/stage156/review.json","path":"left"}}
```

验收时从同一快照先后提交加一、错误接线、非法语法、复制寄存器、恢复加一、撤回；逐稿看实际硬件、首差、测试选择和复用记录。不得保留上次仿真状态。源、计划、暂缓测试、接线合同、镜像和依赖锁任一发生变化都要拒绝旧快照，包括字节数和修改时间不变的情况。改变程序后旧快照不能使用，原程序和输入恢复后仍能验证原草稿。性能另用[修改效率复查](../../docs/measurements/ai-edits/README.md)的三个工程，按同等强度比较新进程、常驻首次和热修改。

## 复测

从仓库根运行。第一行用 Rust 回归验证同进程复用、改稿和故障恢复。隔离回放在 Linux x86-64 上需要宿主 Python 3.10+ 和 bubblewrap，`prior` 为另一个支持 `assist --review` 的普通程序（本次使用 `4a0af7b5`）。传入旧 XDL 程序时，验证器从 `4a0af7b5` 提取当时的工程、计划和激励取旧令牌，另用当前 Xumi 文件复核拒绝与恢复。如未提供 `--prior`，输出中的 `stale_program` 为假，表示未测跨程序失效。

```sh
cargo test --locked --test review_session --test assist_cli --test session_v1 --test session_reuse
python3 -B -m experiments.stage159 "$x" --prior "$prior"
python3 -B -m experiments.stage159 "$jit" --static-orc --prior "$prior"
```

[隔离回放](__main__.py)只挂载待测程序、只读工作副本和普通版所需的系统运行库。程序在没有仓库和 Python 的环境中直接执行 `assist` 和 `--session-v1`。先由 CLI 保存快照，V1 连续处理七条请求，再把 V1 的快照交给新进程复核全部测试。用另一程序的令牌时，先拒绝，换回正确令牌后成功。失败项有意注入，V1 进程最终退出 1。任何偏离独立判据的回复都会使宿主检查失败。

[调用方法及结果](../../docs/stage-159.md) · [计时方法](perf/README.md)

## 从系统调用核对读取次数

Linux 宿主可另用 strace。三次相同查询中，计划的三项测试各自使用 `public.jsonl`。应看到程序自身只被打开 1 次，而 `public.jsonl` 打开 3 次：每次请求都验证当前字节，但每条请求内不重复打开。

```sh
x="$PWD/target/release/xumi"
w=$(mktemp -d)
(
    cd experiments/stage156hold/hub || exit 1
    q='{"version":1,"top":"hub.xum","libs":["frame.xum","unframe.xum","bypass.xum"],"review":{"plan":"review.json"}}'
    printf '%s\n' "$q" "$q" "$q" | strace -qq -e trace=openat -o "$w/log" "$x" --session-v1 > "$w/replies"
)
grep -Fc "$x" "$w/log"
grep -Fc public.jsonl "$w/log"
```
