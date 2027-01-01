# 显式指定硬接口、通道和差分脚

同一份[单拍采样电路](../experiments/stage190/interfaces/sample.xum)可用普通寄存器实现，也可要求它占用某个有固定接线的接口。后者不仅锁定功能，还要锁定站点、通道、控制脚和专线。示例在同一对导线之间提供两条时钟路由：普通路由的最大时延是 3 ps，专线是 6 ps。要求专线时，任何档位都不能为少花 3 ps 换成普通路由。

## 先定义器件允许的组合

[完整器件](../experiments/stage190/interfaces/device.toml)在 [schema 2](stage-184-description.md) 上加可选能力 `interfaces`。以下为其中一个接口的声明。这里的 `reference`、`receiver` 等是器件里的实际站点，不是应用模块或设计信号。

```toml
[interfaces.modes.serial]
channels = ["lane"]
model = ["receiver"]
paths = [
    {from="reference", to="receiver", pin="trigger", via=["spine"]},
    {from="reset", to="receiver", pin="clear", via=["release"]},
    {from="pair", to="receiver", pin="CLK"},
    {from="receiver", to="result", pin="sense"},
]

[interfaces.modes.serial.ports]
reference = {site="reference", role="clock", bank="west", differential=true, shared=true}
clear = {site="reset", role="reset", bank="west", shared=true}
data = {site="pair", role="input", bank="east", differential=true}
out = {site="result", role="output", bank="east"}
```

- `[interfaces]` 中 `banks` 为封装脚到 bank 的对应表。与[时钟网络](stage-189.md)重合的脚必须在同一 bank。`pairs` 按正脚到负脚排列，要求同 bank 且互不重叠。没有引出或缺少依据的模式在 `blocked` 中注明原因，不得同时列入 `modes`。
- 每个端口绑定一个实际 I/O 站点、bank 和角色。输入可声明 `shared=true`；只有两边都许可并使用相同站点、信号和角色才能共享。差分输入或输出都以正脚绑定一个数字信号，同时占用负脚。差分与单端对应不同站点模式，实际配置值和资源复用仍由站点声明。
- 非空 `model` 列出专用实体。当前可由 `register`、`fixed` 组成，沿、复位极性、复位值及真值均由实际站点引用的模式决定。`channels` 中每一项都必须是这些实体真正占用的排他资源。共享模式要另按实际资源冲突检查，不能用通道总数判定可用。
- 一条 `paths` 把站点的唯一输出接到目标站点的物理输入脚。省略 `via` 表示同一导线；否则按顺序列出经过的具名开关，终点极性必须正确。上例的物理脚 `CLK` 是数据输入，`trigger` 才是时钟脚。编制时检查角色、缺脚、重复驱动、组合环、引不到输出的站点和不可达路径。

## 再给出工程的实际接线

在 [引脚文件](../experiments/stage190/interfaces/serial.json) 的 `interfaces.modes` 中，以模式名指定每一个端口对应的顶层信号位。原有 `pins` 仍指定这些信号的封装脚。可选 `interfaces.reserved` 列出已被其他板级功能占用的脚。错封装、保留脚冲突、缺模式、端口错配和两接口争同一通道在绑定时拒绝。

[实现器](../src/fabric/interface.rs)用已布线并通过配置复查的实际网重新核对所有专用站点、端口和开关，再让合格方案参与时序与九档选择。没有接口请求时，不得把专用模型站点或差分站点当普通单元。程序不插入握手、不加流水，也不改设计的复位语义。查 `report.json` 的 `device_bindings.interfaces` 对照器件声明，`interface_bindings` 为实际板级请求。

## 如何判定接口可用

[两字节复跑](../experiments/stage190/interfaces/README.md)分别检查 PCIe 应用侧发送机会、DDR 输入采样、SerDes 接收和片上互连信用返回。五种公开组合各有独立的[字节与时序预期](../experiments/stage190/interfaces/oracle.md)。这些配置只覆盖例中明确声明的数字行为：链路状态是外部输入，测试不推断建链过程；存储选通只取上升沿；片上信用用封装脚注入和观察。模拟差分电气行为、完整硬核协议、厂商器件数据及实测均需各自证据，不能凭一次接口绑定签核。
