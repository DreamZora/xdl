# 让 x16 接线传送一个完整的字

2027-01-02 UTC · 基线 `310d2fcd` · [22 球与反例](pins.md) · [第 194 阶段](../../../../docs/roadmap.md#从算法改进到厂家对照)

[原理图 v1.4 第 11 页](https://www.efinixinc.com/docs/ti60f225-dev-board-schematics-v1.4.pdf#page=11)标出的 U14 为 W958D6NW。本题按该器件 [A01-007，2023-03-14，表 1～4、图 6～11](https://e2e.ti.com/cfs-file/__key/communityserver-discussions-components-files/908/W958D6NW-256Mb-HyperRAM-3.0-x16-WLCSP30-datasheet_5F00_A01_2D00_007_5F00_20230314.pdf#page=10)选择线性、存储空间、一次一个 32 位字。只用公开信号和协议事实，自行实现控制器与检查器。未使用厂家设计、工具或仿真库。开发套件名不能用来保证所有板上装的是同一速度级或存储型号。

## 预先固定数字边界

- [LiteX-Boards #932](https://github.com/litex-hub/litex-boards/pull/932) 的原问题是 A7 漏驱动。因此除了查接脚，还须从接收端检查 CK# 确实逐拍与 CK 相反。[LiteX #2691](https://github.com/enjoy-digital/litex/pull/2691) 和 [7ab956b 的时序定义](https://github.com/enjoy-digital/litex/blob/7ab956b/litex/soc/cores/hyperram/core.py#L350-L439)给出固定双延时、先高半字的接口实例。该项目使用专用 DDIO 与校准。本题只在 100 MHz 数字控制时钟下表达 25 MHz CK，按上电默认固定 2 × 7 的案例检验，不借用它的校准或硬件性能结论。
- 约定上层保证上电、复位和器件恢复时间，`ready` 仅表示控制器空闲。系统时钟上升沿采到 `valid & ready` 记 n=1，锁存地址、方向、写入数据和字节使能。直到 n=69 片选有效，n=2、4、6、8、10、12 交替沿发送六个 CA 字节；高八位主动置 0。寄存器空间、可变延时、连续突发不在本次范围。空闲 CK 为低，CK# 为高。
- 23 位字地址：CA[47] 区分读写，CA[46:45] 为 01，CA[35:16] 和 CA[2:0] 分别承载地址高二十位和低三位，保留位为零。CA 时主机不驱动 RWDS，两条线均高指示双延时。随后留出 13 个等待钟，写在 n=61 起给两个低电平作前导，n=66、68 分别采样高、低半字。RWDS0 和 RWDS1 为低、高字节的高有效屏蔽。读时从端分别在这两沿送出数据，控制器在 n=67、69 检查两根 RWDS 的 11、00 并采样。n=70 片选释放且完成仅一拍，n=74 重新就绪。
- 完整读写检查、16 种掩码、地址最高位与低三位、跨字节、空闲和忙时的额外请求、复位中止、错误的初始延时提示及读选通缺失。假定读数据在选定的采样窗口已稳定。读错时不发布错误数据为有效读结果。只改变一根读选通也必须检出，不能仅查询第一根。用独立 Verilog 接收端核对三态总线与已接入的 22 个球；CK# 悬空、低高字节混接、掩码颠倒、提前驱动和半字顺序错误均须拒绝，恢复后通过。原生运行与外部回放均走 Actions。

## 运行

在仓库根用单个 Xumi 导出核心。用作首差回归的 `trace.py` 不属于生产依赖。

```sh
p=experiments/stage194/ti60/hyperbus
out=$(mktemp -d)
xumi "$p/hyperbus.xum" --emit v --map -o "$out/core.v"
xumi "$p/hyperbus.xum" --verify-map "$out/core.v.map.json" --verify-v "$out/core.v"
```

在 GitHub Actions 的 Ubuntu 26.04 x86-64 运行器上，使用 Python 3.11+、curl、bubblewrap 和 Icarus Verilog。两处可公开访问的输入仅交给[独立绑脚审计](binding.py)，不要把上游代码或工作簿放进交付包。

```sh
python3 -B -m experiments.stage194.ti60.hyperbus target/release/xumi "$RUNNER_TEMP/hardware/ti60-hyperbus"
```

[核对器](__main__.py)以干净的临时目录运行。Xumi 侧只挂载解释器、必要的系统库、实验源码与向量。初始复位和空闲后，第一笔写到第 65 拍被复位中止，不产生应答；恢复后 16 对读写、3 个故障输入和 1 个正常读合计 36 次应答。读数据半字互换应在样本 213 报 `E_MISMATCH`。全部 2,733 行都有沿后期望。原生检查中的中止和快速恢复只检验同步控制，不用其短间隔驱动真实存储器。

外部对照把 [控制器](hyperbus.xum) 的实际 RTL 连到 [三态球位](pins.py)，再由[独立接收端](wire.md)采样。核对 `report.json` 的 `connections`、`native`、`wire` 与 `checkout`，并保留 `core.v`、`core.v.map.json`、`pins.vh`。若某个故障未按预定方式检出，保留该次首差，不以其余通过项替代。

## 修正上电前提：CK# 互补不等于存储器已经选用差分

2027-01-02 UTC · 初稿 `a71694d3` 的四次事务有一个未满足的前提：控制器驱动两条互补时钟，[W958D6NW 表 11](https://e2e.ti.com/cfs-file/__key/communityserver-discussions-components-files/908/W958D6NW-256Mb-HyperRAM-3.0-x16-WLCSP30-datasheet_5F00_A01_2D00_007_5F00_20230314.pdf#page=24)的 CR1[6] 复位后却为 1（单端）。原稿没有写它。第一轮预期只说明已切换模式后的行为，不计作完整接入。以下替代上文由上层等待外部恢复、排除所有寄存器访问和 2,733 拍的运行条件。

- 只要电源稳定，控制时钟为 100 MHz，上层先保持同步复位至少 200 ns。[表 15、17](https://e2e.ti.com/cfs-file/__key/communityserver-discussions-components-files/908/W958D6NW-256Mb-HyperRAM-3.0-x16-WLCSP30-datasheet_5F00_A01_2D00_007_5F00_20230314.pdf#page=31)要求 RESET# 撤销后留恢复时间。先验 21 拍复位。控制器在首个非复位沿拉高 RESET#，保持片选关闭，等满 15,000 个间隔即 150 µs 才开始初始化。在此期间 `ready` 必须保持为零。
- 按[表 5、§9.2](https://e2e.ti.com/cfs-file/__key/communityserver-discussions-components-files/908/W958D6NW-256Mb-HyperRAM-3.0-x16-WLCSP30-datasheet_5F00_A01_2D00_007_5F00_20230314.pdf#page=19)首次写配置寄存器 1，前六字节应为 `60 00 01 00 00 01`，零初始等待，紧跟 `ff 81`。只改时钟选择，保留位用默认值、低两位为只读；RWDS 全程由主机释放。该事务不产生上层完成应答。以启动拉低 CS# 为第 1 拍，第 17 拍释放数据，第 18 拍释放 CS#，第 22 拍才重新允许用户请求。
- 中断一笔活动写操作后再复位，须等满恢复时间并重新发配置，先后向从端提供不同的 RWDS 提示，均不影响写 CR1。继续检查原来 36 个数据请求。两轮 21 + 15,022 拍，外加被取消的 65 拍和 36 × 74 拍，共 32,815 拍。读顺序错误应在样本 30,295 检出；把 CR1 改回单端则先在样本 15,036 的配置低字节检出。外部接收端也要独立拒绝单端模式错稿。
