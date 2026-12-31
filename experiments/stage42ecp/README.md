# 42a · ECP5 块 RAM 证据

## 事前判据

以 `bd5a2d6` 的 [39b](../../docs/stage-39ecp.md) 归档和两份生成目录为基线。复查深度 256、512 的手写 SV、可选 SV 和可选字级 RTLIL 这六组原始映射，不得用 `-nobram` 取代。每组应有四个 DP16KD，两端宽度均为 36，输出不另寄存、同步复位、共用正沿时钟，A 写 B 读。字级的 CEB 常开，另两组由 re 控制。逐位掩码使每条 9 位通道只有一位参与 16 位数据。

1. 核查本机与公开可复查的模型来源、精确参数、镜像、同址冲突和控制优先级。顶层能编译、能例化或能布线均不足以证明可执行。若有独立适用模型，应运行原始网表，按 39b 全激励核对两个输出，并注入镜像或掩码错误。若只有黑盒，保留实际首差、判作未验。不得用猜出的理想 RAM 冒充器件依据。
2. 按实际参数、读写连线和使用中的数据位重建 INITVAL，逐地址核对每位初值。检查 4 个写使能、数据和地址的实际对应关系，覆盖同址掩码、异址、关读写入、复位屏蔽。改变初始化位和至少一根控制线，判据必须能拒绝。静态初值一致不能推断内部上电或同址读值。
3. 即便不能证明存储本体，也要独立检验外部合并对冲突输出的依赖。只给黑盒返回端施加互相矛盾的值，区分被覆盖的位与保留的位，测试混合掩码及停读。分开记录有条件的接口验证和器件功能验收。保留可执行的分布式映射，检查同一份输入和轨迹。

本项仅修改实验和报告，不改变编译器、器件模型或默认选择。

## 首次探测后的补充判据

原 39b 激励中，逻辑查询与写入同拍，并不保证下一拍块内实际写入时也在读，尤其在局部掩码写入之后。增加 24 组同址输入，每组包含写入、紧接着读、停读。对原映射在物理冲突沿独立扰动被写块的返回，检查写中位和保留位是否依赖返回值。再用相同的 24 种掩码核对可执行分布式网表的实际 q 与 delayed。分布式路径不注入任何返回值。

## 重建和离线核验

按[39b](../stage39ecp/README.md#从仓库根复测)准备 0.52 仿真库与 ECP5 数据库。用 [37 的模型入口](../../docs/stage-37.md#重放与证据边界)获取固定的 0.72 仿真库，有本地副本时只需把 `--models` 指向其中的 techlibs。无需安装 0.72 综合器。输出路径须尚不存在。从仓库根执行。

```sh
python3 -m unittest discover -s experiments/stage42ecp -t .
cargo build --locked --release --bin xumi
cargo build --locked --release --bin xumi --target-dir target/forward --features experimental-ram-forwarding
cargo build --locked --release --bin xumi --target-dir target/word --features experimental-rtlil-forwarding
mkdir -p target
base=$(mktemp -d target/replay42ecp.XXXXXXXX)
python3 -m experiments.stage37.fetch v0.72 "$base/new"
python3 -m experiments.stage42ecp --models "$base/new/techlibs" --out "$base/run" --jobs 3 --compare
```

命令重建六组原始映射及各自的分布式替代配置。新编译器摘要变化单独提示。硬件产物、资源、布线端点、模型、首差与轨迹必须符合归档。若原库已有实现或工具结果发生变化，需重新核查来源和行为。原始黑盒拒绝只是判错成功，不计入器件功能通过。

每个子目录保留 `native.json`、`distributed.json`、两版库的 `*.trace` 与层次检查日志。`native.edge` 的 W 行依次列拍数、注册写掩码、写入数据、写地址和读地址。M 行列掩码、实测使能、写请求沿后两种返回下的 q、下一沿返回零时的 q 和 delayed、返回一时的 q、返回 X 时的 q、停读沿后的 q 和 delayed。R 行逐一核对返回位。定向分布式网表结果在 `targeted/`。见[结果与限制](../../docs/stage-42ecp.md)。
