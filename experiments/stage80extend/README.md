# 80　XExtend 取证约定

以 RC1 包与 SHA256 前八位为 f80900b2 的目标程序为对照。按[78 的预选](../../docs/stage-78lib.md)只考虑 (W,E)=(8,1)、(8,3)、(16,3)、(32,2) 的零扩和符号扩展。默认参数和其他合法值仍为对照，不能由此推断任意宽度。

- W、E 为正且 E≤W。两个输出都是 W+E 位，低 W 位原样传递，高 E 位分别为零和符号位重复。组合、无时钟、无复位、无状态、无副作用。正常、越界和未知位分别检查，四种输出综合前后不应凭空新增逻辑。
- 用早期 FIR 的 16→19 补符号、VideoEdge 的 8→11 补零检验，不改乘法、量化或协议。单独替换扩位部分，按独立预期核对两种工程、同宽错接、状态及组合单元。不能把其他库的收益归给本项。
- 由另一上下文独立选择非上述用途、写显式组合工程和独立预期，约束是同时用到两类扩展并包含 8→11。取证前不提供候选源码。记录这种定向保留工程的限制。原稿、仅换入该组件的版本、首差反例分开计。未经独立修改和完整门槛验证不作稳定承诺。
- 旧包程序与源码、参数、接口及锁分别核对。遗漏绑定、同名实现改动、旧锁拒绝和切回单测。不同位宽、错误已知位、时序或成本异常应留原始失败。独立 AI 修改如果未覆盖，交由 82 补齐。

## 定向保留工程与首稿

独立作者选择 PulseWindow 并提交显式首稿及 904 组预期，设计者只限定扩展种类与参数点。旧版作显式与分组迁移对照。再请两名新上下文分别只看一种初始实现，将描述字扩大到 32 位，高低半字各 16 位，触发和时间输出改为 19 位，行为不变，保留各自风格。禁止编译或看对方版本和参考答案。独立判据按高半字补码计算偏移，低半字按无符号计算长度，触发加偏移再加长度均按 19 位回绕，长度非零才使能。覆盖负数、符号边界、上下界、回绕与零宽，反转高字段扩展种类应被检出。两臂各保留一次首稿，不推断普遍效率。

## 从仓库根复测

需要 Python 3.11+、Icarus、Yosys、RC1 原包、开发版和同版启用 LLVM 21 的 ORC。脚本只在临时目录写入工程与缓存。若重建程序摘要不同须先核对构建输入和选项，旧比较器只接收这里记录的 RC1 与开发程序。

```sh
LLVM_CONFIG=llvm-config-21 cargo build --locked --release --bin xdl --features llvm-orc --target-dir target/p80ext/orc
python3 -m experiments.stage80extend --compiler target/release/xdl \
  --baseline target/deliver/rc/dist/kit/xdl --orc target/p80ext/orc/release/xdl >target/p80ext/current.json
cmp target/p80ext/current.json experiments/stage80extend/results.json
python3 -m unittest experiments.stage80extend.test_results
```

复测检查双引擎实际身份和 VideoEdge 存储拒绝。故障只计第一处错接反例。综合用 Yosys 的 `synth -flatten -noabc`，两级 RTLIL 先由 Yosys 导出 Verilog 再由 Icarus 对照。升级使用当前工程工具和不同的实际 xdl 程序，复用[数值库的旧锁检查](../stage80narrow/locks/)，锁内容直接记入结果。单独更新实现后须建立新锁，切回时同时恢复源码与旧锁。
