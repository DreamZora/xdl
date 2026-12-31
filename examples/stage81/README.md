# 校验整帧数据的奇偶性

从仓库根运行。两份清单选择同名库 `demo.parity` 的不同实现，各自的工程锁覆盖库根、成员和配套扩展。两组向量各检查 12 拍：第 4 拍接收帧尾，偶校验报告 `bad=1`，奇校验报告 `bad=0`。

```sh
x="$PWD/target/release/xumi"
"$x" project examples/stage81/xumi.toml --locked
"$x" project examples/stage81/odd.toml --locked
```

[帧校验器](src/FrameCheck.xum)只在上升沿前 `valid & ready` 成立时接收数据。[单字校验](src/Fold.xum)将 W 位输入按位分组，用 `array_reduce` 生成异或树，默认 W=4。最后一个字也参与当前帧的校验，`parity` 只在这次交付时有意义。沿后 `done` 表示刚完成一帧，`bad` 保留最近一次结果。同步高复位优先，丢弃在途帧并清零。

## 换成 9 位，检查尾项受阻

进入本目录，使用显式根和扩展锁。换为奇校验时将 `libs/even` 改成 `libs/odd`，不要同时传入两根。

```sh
cd examples/stage81
set -- src/FrameCheck.xum --lib src/Fold.xum --library-root libs/even \
    --extension status --extension-lock status.lock
"$x" "$@" -P W=9 --verify --sim vectors/stalled.jsonl
```

[7 拍输入](vectors/stalled.jsonl)将尾项阻塞两拍。预期 `completion` 检查 6 次，`hold_verdict` 检查 4 次，`blocked_tail` 命中 2 次。断言核对握手和结果保持；具体奇偶值由上面的工程向量另验。

## 验证绑定后的实际单元

[扩展清单](status/package.toml)把 [held_bit](status/held_bit.xum) 绑定到 [StatusCell.v](status/StatusCell.v)。解释器只运行 Xumi。审阅模型后，显式指定 Icarus 和 vvp，对两种 RTL 各验证 16 个寄存器转移。输出目录必须尚不存在。

```sh
out=$(mktemp -d)
"$x" bind "$@" --device bench --out "$out/cell" --verify \
    --iverilog "$(command -v iverilog)" --vvp "$(command -v vvp)"
```

在 `binding.json` 中确认 `physical_verification` 为 `passed`。实例 `FrameCheck.verdict` 的 `connections` 对应原始设计，`bound_connections` 对应替换后的引脚。这里验证数字行为，不判断器件时序。

## 用 Make 切换根与检查恢复

可选的 [Makefile](Makefile) 同时输出逐拍轨迹、源码图和逻辑、绑定两种 RTL。每次构建只在命令成功且 `build/verified` 存在时使用产物。

```sh
export XUMI="$x"
make MODE=odd
make MODE=even
```

用 `make EXTRA_ROOT=libs/odd` 制造同键冲突，预期 `E_LIBRARY`；用 `make MODE=even ROOT=libs/odd` 将错误库接入偶校验向量，预期第 4 拍报告 `bad` 不同。恢复默认配置后重新运行 `make`。

改动库或扩展后先检查变更原因。确认变更时，在本目录用 `"$x" project xumi.toml --write-lock` 和 `"$x" project odd.toml --write-lock` 更新工程锁。如改了扩展，还要用 `"$x" --extension status --emit extension-lock -o status.lock` 更新独立绑定用的扩展锁，再运行数字验证。
