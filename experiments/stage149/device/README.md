# 两组相同写入量、不同相交率的 HX8K 试验

## 预登记

程序基线 `3f2e46a8`，电路与工具起点 [第 138 阶段两写两读合同](../../stage138/device/README.md)。选择入口不参与生成预期。两组输入均为 42 批，传入的是重试前的请求，端口 0 占低位。每拍先按字节表检查读旧和授权，再提交写入。未获准的请求按端口 0、1 顺序各单独重发，重试时关闭读口。停读要保持；复位清读结果、不清表。原始请求按下列次序：

1. 复位后用 8 次单写初始化全部将要碰到的行，交替选择写者。最高和最低行均有读回。未写的其他内容不假设为零。
2. 24 组同时写两次，掩码序列固定。4 组同址互补字节，允许并行；另有 2 组（[稀疏](sparse.jsonl)）或 18 组（[密集](dense.jsonl)）同址掩码相交。其余为异址。两个输入只有写地址不同。
3. 再次复位，下一沿应落地的最后一批授权仍须写入。用 8 批双读取回 16 个字节。每组须接受 56 次写。轮转每次双写只需重试一次，故均为 66 拍。并行遇相交须重试两次，预期分别为 46、78 拍。
4. 两个候选同样以 HX8K-CT256、95 脚、25 MHz 和种子 41 生成硬件。核对 Xumi、映射后、布线后及位流回读的每个观察点。在位流的原始 RAM 模型上，按地址、数据、低有效掩码和实际写沿检查每次授权在下一沿落地两份，共 112 次物理写。登记一次重复写应被拒绝；撤回后须恢复。资源取实际映射与布线结果，不能从策略名称推断。

## 先比较候选，再锁定其中之一

从仓库根试[同一份合同](capture.toml)。只需带第 149 阶段选择入口的 `xumi`：

```sh
x=target/release/xumi
d=experiments/stage149/device
out=$(mktemp -d)
"$x" memory select "$d/capture.toml" --requests "$d/sparse.jsonl"
"$x" memory select "$d/capture.toml" --requests "$d/dense.jsonl"
"$x" memory select "$d/capture.toml" --requests "$d/dense.jsonl" --select banked --out "$out/table"
"$x" memory select "$d/capture.toml" --requests "$d/dense.jsonl" --select banked --out "$out/table" --check
```

前两次的 `fastest_on_trace` 分别是 `parallel` 和 `banked`。第三次显式选择后再验锁。把第四次命令中的请求换成 `sparse.jsonl`，即使选定模块本身没有改变，原锁也必须失效；恢复密集请求后检查通过。参见[资源与逐沿结果](../../../docs/stage-149-device.md)。

## 复测三种策略的实际器件代价

从仓库根运行。宿主需要 Python 3.11+、Yosys 0.52 和同目录 ABC、Icarus 12、nextpnr-ice40 0.9-3、IceStorm 及 bubblewrap；非系统安装将 `XUMI_ICE_ROOT` 指向含 `share/yosys/ice40/cells_sim.v` 的工具前缀，见[工具环境](../../stage119/device/README.md)。每次使用新目录：

```sh
x=target/release/xumi
out=$(mktemp -d)
python3 -m experiments.stage149.device "$x" "$out/run"
diff -u experiments/stage149/device/results.json "$out/run/results.json"
```

[逐项基线](results.json)保留同种子 41 下的实测值。每次选定并验锁后，先把交付模块和逻辑合同逐字节对照 `memory generate` 产物。每种策略只做一次映射和布线，同一份位流读取两组请求，避免把布线差异当作重试收益。运行目录中每个策略下的 `sparse` 与 `dense` 各自有 `events.jsonl`（含实际重试）、`chip.trace`（每沿物理引脚）与 `bank_*.json`（可直接给 `xumi replay writes`）。先看实际计数并确认工具与器件版本相同，再比较时间值。

## 追加对照：行号奇偶分银行

两写者命中不同奇偶银行就同时接受；同银行即使只改不同字节，也只有优先一方接受。单写改变优先权，双写不改变。按上述原始请求，除 4 组同址互补与相交的 2 / 18 组外，其他双写均选中不同奇偶行，所以应分别重试 6 / 22 次，完成需 48 / 64 拍。另验只有一侧开的读使能和去除最低行号位后的物理地址。此项是[初始判据](README.md#预登记)外的分银行对照，保留旧策略原判据。
