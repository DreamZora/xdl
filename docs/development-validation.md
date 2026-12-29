# 开发版使用与验收

[开发版修订](../experiments/integration/build.json) `2cebb527` 已把增量编辑、仿真输入和网表处理直接合入 Rust 源码。默认构建使用这些实现，一个 `xdl` 就能编译、导出和解释仿真。原 [RC2](stage-83.md) 仍固定在 `4332b874`，现有安装包不会随源码变化。没有新增语法、模块名特例或厂商依赖。

## 日常操作

从仓库根执行以下命令即可重放一次工程，再换激励或编辑源码。每次提交完整请求，工具重新读取文件。相同工程可复用已检查的硬件和执行计划，仿真仍从初态开始。输入的两条请求用于核对 `plan_reused` 从 `false` 到 `true`，两次结果都应包含相同的六个采样点。

```sh
cargo build --release --locked
xdl=target/release/xdl
"$xdl" --session-v1 <<'EOF'
{"version":1,"top":"examples/blink/next.xdl","params":{"CLK_HZ":18,"BLINK_HZ":3},"sim":"examples/blink/short.jsonl"}
{"version":1,"top":"examples/blink/next.xdl","params":{"CLK_HZ":18,"BLINK_HZ":3},"sim":"examples/blink/short.jsonl"}
EOF
```

核对已有工程的四种输出时，使用相同的源码、参数、镜像和注释选项。这里在临时目录生成实体和映射，一次检查全部文件。

```sh
xdl=target/release/xdl
work=$(mktemp -d)
for fmt in sv v rtlil gates netmap
do
    "$xdl" examples/blink/next.xdl --emit "$fmt" -o "$work/blink.$fmt"
done
"$xdl" examples/blink/next.xdl --verify-map "$work/blink.netmap" \
    --verify-sv "$work/blink.sv" --verify-v "$work/blink.v" \
    --verify-rtlil "$work/blink.rtlil" --verify-gates "$work/blink.gates"
```

旧工程无需迁移源码。显式库绑定、部分参数覆盖、路径或头部改变时仍保留正常的索引与诊断路径。切换程序时退出常驻会话，用所需版本重新打开。包工具把编译器身份纳入缓存键，切换后第一次构建会重新核对。

## 测量对象

Linux x86-64 静态版 A 由 RC2 源码重建，与原实包逐字节一致。B 从开发版构建，程序 SHA-256 以 `9ffbb5b2` 开头。另从包含相同编译器源码的新工作树独立构建，得到相同的 B。各项性能比较都使用这对静态文件，日常构建的普通 release 另作功能核对。双版本重建入口、环境与全部程序摘要见[统一验收](../experiments/integration/README.md)。

## 编辑到正确结果

完整复用命中时不保留上一轮的重建、复用和时序重绑记录。批量修改先核对全部受影响的头部，防止在后续文件发现重名时白复制整张索引。接线摘要只在查环或成功遍历后按需转入，受预算与传递依赖约束。失败不发布半成品。[失败撤销、交换库绑定和参数补全](../tests/session_reuse.rs)可从 Rust API 复测。

[两工程双窗](../experiments/integration/edits.json.gz)每个窗口分别做 102 轮，含初建共 13,476 份回复。对照 RC2 的两个独立进程，按每轮 B 与 A、R 几何均值的耗时比取中位数。计时含保存和完整结果核对。下表列出改叶、端口、镜像及其撤销，首次报错与修复分开计算。正数表示等待增加，负数表示等待减少。

| 工程与逻辑核 | 六项有效修改耗时变化 | 首次报错 | 同版波动 | 修复后首次正确回复 |
| --- | ---: | ---: | ---: | ---: |
| R6c 10 | −13.81%～−9.32% | +0.34% | 1.72% | −5.78% |
| R6c 12 | −13.87%～−9.32% | −0.75% | 2.58% | −5.53% |
| N4b 10 | −13.67%～−11.34% | +0.31% | 1.72% | −4.54% |
| N4b 12 | −13.84%～−11.50% | +0.40% | 1.71% | −4.33% |

24 项有效修改均通过原提速判据。44 项 P95 和四组进程峰值均未越过 10% 回退线。首次报错墙钟与 CPU 的差异均在同版波动范围内，不能声称首错提速。N4b 的修复耗时虽下降，幅度未达原提速要求。[多包工程和长会话](project-validation.md)另验未保存编辑、锁、连续换工程、描述符和实际驻留。

## 四种输出和实际硬件行为

[硬件对照](hardware-validation.md)在三套系统上重新生成、综合和数字回放，共 24 次。SerialPort 另跑 24 次。三工程的 24 对文件逐字节一致，逐项核对源位置。外部输入保留完整 JSON 语法和重复键检查，Rust 库入口也拒绝直接网表搭配仿真模式。生成端缺少行字段或表会报告 `E_TARGET`。详见[开发版回归](../tests/netmap_verification.rs)。

[独立峰值](delivery-validation.md)采用 378 次新进程。三套工程生成、核验四种输出时的整套峰值比 RC2 降低 74.35%～76.61%。N4b 从 1,352,908 降至 316,420 KiB。此数是完整交付各命令的最高值，不能换算成时间收益或电路面积。
