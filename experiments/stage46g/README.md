# 46g · 同步流控的跨领域复用约定

本轮把 46a 的 XSkid、XFork2、XJoin2、XDelay 逐项带进两个不同的应用。普通 Xumi 使用显式 `std.queues` 绑定。保留全部原例、库接口和已有归档。先固定下表，禁止通过改写握手、缩小输入空间或忽略无效引脚来适配新版本。

| 原始合同 | 对照与风险 |
| --- | --- |
| R4a 的 AxiBridge 向 AW/W 分发写请求，AxiDevice 支持空槽直通并独立保留先到的半项 | 用 XFork2 维护两路确认，两个 XSkid 接收 AW/W，XDelay 保持响应。按原工程的桥、设备和闭环输入分别检查。停顿中不得重复握手，读清与写掩码同沿时保留旧读值与副作用计数 |
| R4b 双主机、三目标 Fabric 的 AxiInbox | XJoin2 按主机保存写地址、保护属性、数据和掩码。到 B 交付才释放，在此沿禁用替换。不能将未配对的半项交给其他主机。按互连顶层全部引脚检查，映射后检查 AXI 端口间无组合通路 |
| 7×5 视频 Sobel 的 VideoEdge 和 Window | 先单独替换结果槽为 XDelay。另给现有数据通路接真实的逐像素阈值输入，产生原始边缘图和二值图两路独立输出。新接口先有显式基线，随后分项换 XSkid、XJoin2、XFork2 与 XDelay，核对分支停顿和同拍换项。新接口的容量与延迟单列，不与原接口直接比较 |

每组先在独立时序与事务判据上核对原版和替换版，再比较资源。沿前判握手，沿后查所有引脚。首个同步高复位前不采样。复位清除在途项，分别记录已交付与丢弃。视频逐帧按已接收像素独立卷积，阈值仅与同序号的有效内点配对，两个输出各交付一次。覆盖两种先到顺序、先后独立停顿、末项停顿、同沿进出、半项与分支在途复位。AXI 的单请求限制与视频流的满速可替换行为分别检查。

默认编译器解释器逐拍回放，ORC 支持的子集独立回放，含 RAM 的明确拒绝单列。逐档检查来源与实际实例，双 RTL 和两级 RTLIL 分别回放综合前后。用相同的 Yosys 通用综合统计状态位、组合单元和逻辑深度。每个组件都保留能编译但改变事务的错误接线，固定首差。资源增加时保留手写对照，不据此改变现有库或语言。

## 复测与导出

本页只复核历史实验。AXI、视频、队列库和比较报告取自 `6677b254`。双主机工程复用 [R4b 生成器](../interconnect/generate.py)固定的 `612db20c` 输入；其 Fabric 模板、BusGrant 和 AxiInbox 与本轮原件逐字节一致。需要包含这些修订的 Git 历史。当前电路另见 [AXI](../../examples/axi_lite/)、[互连](../../examples/interconnect/)和[视频](../../examples/video/)。

从仓库根运行。使用[阶段 43](../../docs/stage-43.md)的默认编译器和 LLVM 21 ORC 构建；已有二进制时可直接设置 `compiler`、`jit`。全量回放使用 Python 3.11+、Icarus 12.0 与 Yosys 0.52。

```sh
work=$(mktemp -d)
git archive abea642 Cargo.toml Cargo.lock build.rs src examples | tar -x -C "$work"
cargo build --manifest-path "$work/Cargo.toml" --release --locked --bin xumi --target-dir "$work/default"
LLVM_CONFIG=llvm-config-21 cargo build --manifest-path "$work/Cargo.toml" --release --locked \
  --features llvm-orc --bin xumi --target-dir "$work/jit"
compiler="$work/default/release/xumi"
jit="$work/jit/release/xumi"
python3 -m unittest discover -s experiments/stage46g -t .
python3 -m experiments.stage46g --compiler "$compiler" --orc "$jit" --quick
python3 -m experiments.stage46g.inbox --compiler "$compiler" --orc "$jit"
python3 -m experiments.stage46g --compiler "$compiler" --orc "$jit" --jobs 4 --compare
```

`--quick` 只省略 HDL 工具。未传 `--orc` 时不运行或对比 ORC。`--compare` 允许重建的二进制摘要不同，核对其他归档内容。另存结果时换成 `--json "$work/queues-uses.json"`，指定尚不存在的文件。输入摘要、各实例、实际引擎、资源与覆盖在[结果](results.json)。分析见[阶段报告](../../docs/stage-46g.md)。

每个 `runs` 键都可导出工程。指定未使用的新目录，程序会复制完整 Xumi 工程和输入，打印该目录下的独立复测命令。故障版预期在报告列明的第一处差异退出。

```sh
python3 -m experiments.stage46g --compiler "$compiler" --export EdgeMask.all target/edge-mask
python3 -m experiments.stage46g --compiler "$compiler" --export Fabric.join target/fabric-join
```
