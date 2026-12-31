# 模块边界的回归合同

在改动编译器和工具前，固定开发基线 `cedfa971`。本组是公开回归，采用普通 Xumi，与 [92 的共享声明实验](../../../docs/stage-92-sharing.md)分开。另一项新应用由独立作者登记工程和判据，检验同宽接线与功能检查的边界。

## 输入与判据

- [区间工程](../../stage92/sharing/monitor/)取 W=3。独立枚举 sample、addr、lo、hi 各 0～7，全量 4,096 组，包含空区间、反向区间和相邻端点。初始均排除上限，报警与译码未命中时的 offset 归零分别检查。分别只改传感器、只改地址窗、同步改两端为包含上限再撤回。另用同库私有模块复用共同规则，要求和两个局部函数同针脚同行为。规则只改一端时，另一端的行为与特化都应保留；统一改错时须能定位到首个反例。
- [流水线](../../stage91/composition/fixture/)取 (N,W)=(3,3)，主链和镜像有不同的特化。用[独立队列模型](../../stage91/composition/__init__.py)核对 15 拍，覆盖首次复位、停顿、无效载荷和再复位。分别重排顶层、子级和两端的 Link，按名连接不应依赖字段顺序。Word 只改一端必须拒绝，两端一起改应保留引脚行为。和[按字段、合并状态](../../stage92/wrappers/)两种写法比较端口顺序、字段身份与方向、状态路径、寄存器位数和通用综合代价。
- **先放入可编译但行为不同的同名旁路**，涉及顶层目录和嵌套导入。显式根正确时来源清单和展开电路不受影响；撤掉库根、漏写导入、读取私有成员或局部声明必须在实际引用处拒绝；显式加入两个同名来源时不能按目录顺序任选。
- 每次改动均先对照干净进程与同一常驻 V1 会话的诊断或成功结果，再撤销并核对原产物及轨迹。有效工程核对 signature、IR、映射、双 RTL、两级 RTLIL 与逐拍期望。硬件观察采用 Icarus 和 Yosys，逻辑量按 Verilog 的 `synth -flatten -noabc`，不推断目标时序。

## 复测

需要 Python 3.10+ 标准库、Icarus、vvp 和 Yosys。由仓库根执行，`--compiler` 直接选择本次回放的程序。原始输出是 JSON。

```sh
cargo build --locked --release --bin xumi
x=target/release/xumi
python3 -m experiments.stage93.boundary --compiler "$x"
python3 -m experiments.stage93.boundary.fresh --compiler "$x"
XUMI="$x" python3 -m unittest discover -s experiments/stage93/boundary -t .
```

在本目录 [scope](scope/) 中，库键 `demo.devices` 的成员 `band` 和 `window` 只共用一个私有比较模块。无需配套工具便能编译工程：

```sh
d=experiments/stage93/boundary/scope
target/release/xumi "$d/Monitor.xum" --library-root "$d" --emit source-graph
target/release/xumi "$d/Monitor.xum" --library-root "$d" --emit sv
```

[双工位抽检](fresh/README.md)提供独立的同宽端点检查与激励。完整[对照结果](../../../docs/stage-93-boundary.md)含漏检、等价改写与校验来源的方法。
