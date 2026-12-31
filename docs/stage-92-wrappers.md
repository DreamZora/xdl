# 第 92 阶段　用普通模块收拢重复声明

**记录只在一个模块内构造和保存时，优先让该模块接收、返回具名字段。** 在[第 91 阶段的双库工程](stage-91-composition.md)里，这样能把 `Word` 的两份声明减到一份，顶层源码、全部实例路径和寄存器路径都保留。要连 `Link` 的重复声明也去掉，可以把寄存器并入一级模块，但已有调用端和探针需要迁移。

三种写法的外部签名逐项相等，逐拍输出和通用综合成本一致。两种封装都未拦住同宽控制线误接，也没有让其他模块直接复用局部类型或函数。[实现与实测](../experiments/stage92/wrappers/)提交于 `b8addb2f`，可查[原始计数与首错](../experiments/stage92/wrappers/results.json)。

## 三种边界

| 写法 | 源码文件数，含索引 | 从原稿修改、移出文件数 | Word / Link 声明数 | 重排 Word 改几份 | 特化定义数 | 实例路径数，含顶层 |
| --- | ---: | --- | --- | ---: | ---: | --- |
| [手写重复声明](../experiments/stage91/composition/fixture/) | 5 | 0、0 | 2 / 2 | 2 | 5 | 5、9、11 |
| [Register 按字段接线](../experiments/stage92/wrappers/fields/) | 5 | 2、0 | 1 / 2 | 1 | 5 | 5、9、11 |
| [Stage 同时保存状态](../experiments/stage92/wrappers/merged/) | 3 | 2、2 | 1 / 1 | 1 | 3 | 3、5、6 |

路径数依次对应 (N,W) 为 (1,1)、(3,3)、(4,33)。N 是主链级数，镜像另有一个 W+1 位的特化。三列均只写一份 `choose`。原稿已把选择函数放在 Register 内，重复来自两个模块各自写下同一记录和同一方向接口。表中的改动按设计文件计，脚本与报告不在内。移出指不再给这个工程传入该模块和索引，原件未动。

- 原稿中的 Stage 构造 `Word`，Register 接收和返回同名同布局的记录。只调换 Register 字段顺序时，三个参数点都在 Stage 第 7 行第 15 列得到 `E_TYPE`，指出第一项 data 与 valid 不匹配，并指向 Register 第 1 行第 68 列的形参。再同步修改 Stage 后通过。
- [按字段接线](../experiments/stage92/wrappers/fields/Stage.xum)时，原顶层和两个库索引不变。`d_valid`、`d_data` 进入 [Register](../experiments/stage92/wrappers/fields/Register.xum)，由它构造记录、选择新旧值，再分别驱动 `q_valid` 和 `q_data`。记录次序从此属于 Register 内部。Stage 与 Top 两端仍分别声明 Link。
- [合并状态](../experiments/stage92/wrappers/merged/Stage.xum)后只从 `demo.pipe` 导入 Stage，使用普通字段端口。顶层对外仍为 `sink src:Link` 和 `source dst:Link`，对内改为 `a_data`、`b_ready` 等信号，Stage 上原来的六个接口字段不再带有 `interface_pins` 信息。每级时钟、复位和使能语义不变。

## 外部结果与内部排查

| (N,W) | 展开后的寄存器位数 | 通用综合后触发器数 | 同宽使能误接第 3 拍应得 / 实得 |
| --- | ---: | ---: | --- |
| (1,1) | 5 | 2 | 3 / 2 |
| (3,3) | 17 | 12 | 13 / 10 |
| (4,33) | 171 | 136 | 8589934597 / 8589934602 |

每种写法、每个参数点均回放[同一组 15 个样本和队列预期](../experiments/stage91/composition/__init__.py)。复位优先，禁止推进时全链保持。允许推进时即使 valid 为零也移入数据。解释器与显式 ORC 逐拍对照沿前、沿后四个输出，首个复位沿前为未采样。另用 Icarus 对照四种输出综合前后共 30 个电平观测点，包括复位前数据未知、反向 ready 已知。更换字段顺序后再跑相同检查。

通用综合采用 Yosys 0.52 的 `synth -flatten -noabc`。四条路径均检查实际端口、驱动和组合环。三列均无独立组合单元，复位和使能在触发器单元内。展开状态为 N×(W+1)+W+2 位，综合后为 N×(W+1) 位。[硬件对照](../experiments/stage92/wrappers/hardware.py)按实际线号查到 `mirror_data` 的每一位均与首级保存字共线，重排后按新位序核对。镜像没有额外可见的独立存储需求。这组计数不能推导器件时序或布线结果。

**同宽误接。** 只把镜像的推进条件从 `dst.ready` 改为 `src.valid`。三种写法都能编译，映射引脚实际引用随之改变。两种引擎都在第 3 拍沿后首次偏离正确预期，只有镜像输出错误。顶层端口同宽且方向合法，仍需检查期望端点与暂停行为。这个反例只做编译、映射和双引擎对照。

**布局漂移。** 双 RTL 仿真直接读首级 `saved`。在 (3,3) 第 2 拍，valid 为 1，数据为 5。原布局得到 `1101`，把数据提到 valid 前面，得到 `1011`。三种写法都观察到这种变化，顶层仍给出相同结果。调试工具若按内部位号切片，必须与布局一起更新。公开位串若承诺固定次序，需要在正式接口明确位序并单独验收。

## 旧信号能否继续使用

以下取 (3,3)。网表映射、旧调用者重编译和原始双 RTL 内部观察分别核对。

| 旧用法 | Register 按字段接线 | 合并 Stage |
| --- | --- | --- |
| 直接使用旧调用源码 | Top 原稿可用。旧 Stage 仍绑定输入 d，接新 Register 时在第 7 行报 `E_PORT` | 旧 Top 第 12 行读 `u[1].a.ready` 报 `E_NAME`，新写法为 `u[1].a_ready` |
| 首级状态 `Top.u$gen$0.bank.saved` | 名字和层次保留，声明从 Register 第 5 行移到第 7 行 | 变为 `Top.u$gen$0.saved`，声明在 Stage 第 8 行 |
| Stage 的 `r`、`bank.q` | 映射改为 `bank.q_valid` 和 `bank.q_data`。直接读旧 `bank.q` 报 `E_NAME` | 不再有 bank 层或 r，Stage 从 saved 驱动字段 |
| `choose` 的内部结果名 | 名字中的调用行号由 6 变为 9 | 名字中的调用行号由 6 变为 10 |

三列都拒绝从 Top 读 `mirror.r` 和 `mirror.saved`。能在 RTL 调试层次看到内部信号，并不赋予上层 Xumi 对它的读取权限。调用行号生成的临时名也不宜作为跨版本接口。

**适用条件。** 生产和消费记录的逻辑能归同一处维护时，按字段封装可降低布局维护成本。如果多个独立模块都需要构造同一记录、静态核对同宽类型身份或调用同一函数，拆字段会失去跨模块记录核对，仍应与共享声明的方案比较。如果已有工程依赖内部端口、方向信息或状态路径，应先确认迁移范围。本例仅检验一个工程的三种组织方式，不能据此决定采用新语言语法。

## 从仓库根复测

需要 Python 3.10+、默认构建和 LLVM ORC 构建、Yosys、Icarus 与 vvp。默认路径见[入口](../experiments/stage92/wrappers/__main__.py)，可传 `--compiler` 和 `--orc`。第二条命令只离线核对原件摘要、预期、计数和故障记录。

```sh
python3 -m experiments.stage92.wrappers
python3 -m unittest experiments.stage92.wrappers.test_wrappers
```

运行入口默认逐项比对归档。要另存本轮结果，可加 `--save target/wrappers.json`，目标文件必须不存在。第一次使用本机工具环境时先执行 `source target/p38/env.sh`。双构建分别放在 `target/stage92/default/release/xumi` 和 `target/stage92/orc/release/xumi`。
