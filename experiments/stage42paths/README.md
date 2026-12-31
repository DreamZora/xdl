# 42b 目标选择的实测数据

## 事前约定

从 `bd5a2d6` 沿用 [39b](../stage39b/README.md) 和 [39ecp](../stage39ecp/README.md) 的同一组 16 位同步读新值电路。将两套器件的测量结果供工程侧按编译器、源码、镜像、输出字节与目标身份核对。使用普通 Xumi，不按模块或容量改变编译器选择。

- 对深度 8、256 和原始镜像、首行 `5a91` 改为 `0000` 各跑默认 SV、默认字级、手写 SV、实验 SV、实验字级。激励与 39b 完全相同，写入数据也不随初值变动。每次更换镜像独立编译、综合、布局布线。检查两个输出沿前沿后所有已定义样本，核对首差和末尾排空，要求旧产物被新镜像预期识别。
- HX1K 与 ECP5 各用同一份导出文件，沿用 39b 的固定器件、种子及 25 MHz 时钟。分别统计硬 RAM 或分布式存储、触发器、逻辑单元与全部 16 个下游寄存器的数据路径。HX1K 使用布线 SDF 与解码位流。ECP5 使用映射网表仿真和布线后详细时序。原始镜像必须与上轮输出、资源、延迟及可执行模型轨迹相符。
- 超容量必须保留真实放置失败且不能附加成功路径。若 ECP5 使用 Yosys 模型中的黑盒块，标记缺模型，另行运行 `-nobram` 的独立配置。不可用后者替代原始结果。
- 单独去除一次运行的显式时钟目标，工具能给出频率也不得通过。对两器件各破坏一个下游数据端点的时序证据，保持全局频率，要求覆盖检查报错。不能混淆未约束、端点缺失与真实违例。

## 复跑

见[结果与使用边界](../../docs/stage-42paths.md)。从仓库根使用 Python 3.11+，离线测试无需外部硬件工具。硬件重建按 [39b](../../docs/stage-39b.md#从仓库根复测) 与 [ECP5](../stage39ecp/README.md#从仓库根复测) 准备同版工具、原语和芯片数据库。非系统安装分别设置 XUMI_ICE_ROOT 和 XUMI_ECP_ROOT，确保两个 nextpnr 程序及运行时依赖可用。固定的 25 MHz 只覆盖本实验同步路径。

```sh
set -eu
python3 -m unittest discover -s experiments/stage42paths -t .
cargo build --release --locked --bin xumi
cargo build --release --locked --bin xumi --features experimental-ram-forwarding --target-dir target/forward
cargo build --release --locked --bin xumi --features experimental-rtlil-forwarding --target-dir target/word
base=$(mktemp -d target/targets42.XXXXXXXX)
python3 -m experiments.stage42paths --jobs 3 --out "$base/build" --compare-rebuild
python3 -m experiments.stage42paths.placement "$base/build" --compare
```

默认读取上述三份 release，也可用 `--compiler`、`--rtl`、`--word` 明确指定三个程序的路径。每次输出使用新目录，按 `深度-写法-镜像` 保留文件及诊断。原版二进制可用 `--compare` 逐项核对。更换程序时，`--compare-rebuild` 仅允许更换三个真实程序的摘要及相应引用。实际导出、硬件工具、模型、布线、引脚、逐位时间、轨迹和反例仍应完全一致。未给比较选项时仍核对源例、两种镜像、独立预期、旧器件结果和覆盖完整性。
