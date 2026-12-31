# 第 95 阶段　补码全积传到比较和端口

开发版已在[第 104 阶段](stage-104.md)正式支持 `sint[W]`。以下保留第 95 阶段原有写法和未采纳首版的原因。

**当时的工程用 `uint` 传递位型，按补码解释时显式处理符号位。** 需要共享比较器时可选用普通 Xumi 的 [`signed_order`](../experiments/stage97/components/lib/trial/signed_order.xum)。原生 `sint[W]` 在[独立探针](../experiments/stage95/signed/README.md)中可用。它能拦截混合符号运算和端口误接，但首版放过了同名记录，还会让旧工具把有符号的宽加当成无符号溢出。修订版修复了这些问题，改变了哪些声明合法及输出格式。原独立题已经公开，不能代替修订版的独立验收，本轮保留实验。

## 现有工程怎样写

[旧反例](stage-91-types.md)的 `111` 和 `01` 作为补码相乘，乘积为 −1，五位编码为 31。原有 `smul(a, b) > 0` 比较这个编码，结果为真。需要判断数学结果为正时，用下列写法。这里 `a`、`b` 的位宽分别是 A、B。

```xumi
let full = smul(a, b)
let positive = !bit_at(full, A + B - 1) & (full != 0)
```

比较两个同宽补码数，符号不同则负数较小，符号相同再比较位型。见[显式控制器](../experiments/stage95/signed/plain/Control.xum)和[组件写法](../experiments/stage95/signed/library/Control.xum)。两者逐拍结果相同，后者需要显式提供实验库根。缩位、饱和和半值取偶继续由[组合调用](../experiments/stage95/signed/Quantize.xum)选择，例如先 `numeric.round_even` 再 `numeric.narrow`。需要向负无穷取整的乘加应使用算术右移，不能换成半值取偶。

## 实验类型和转换

[首版补丁](../experiments/stage95/signed/sint.patch)从 `cedfa971` 构建，冻结于 `520b783a`。[修订补丁](../experiments/stage95/signed/review/revision.patch)为 `1f649903`。比较器通过翻转最高位转成无符号顺序，宽加先复制一位符号再相加。仿真输入和输出仍为非负整数表示的位串。检查[类型错接](measurements/stage-95/signed/faults.json)时先看源码位置、实参和形参，不能从 RTL 引脚的位宽推断符号。

| 需求 | 现有写法 | 修订探针 |
| --- | --- | --- |
| 三位常量 −4 | 显式位型 `let x: uint[3] = 4` | `let x: sint[3] = -4`。范围 −4…3，超界 `E_RANGE`。只支持十进制负字面量，宽度和展开参数仍为自然数 |
| 同宽比较和三元选择 | 先判断符号位，或用比较组件 | 两个 `sint` 直接比较，三元分支同号同宽。与 `uint` 混用报 `E_TYPE` |
| 全积 | `smul(uint[A], uint[B])` 产生 A+B 位 `uint` | 旧规则保留；`smul(sint[A], sint[B])` 返回 A+B 位 `sint`。拒绝与 `bit` 或异号类型混乘 |
| 等宽加减和进位 | `+%`、`-%` 回绕，补码宽加先各扩一位 | 回绕保留原类型，两个 W 位 `sint` 的 `+&` 结果为 W+1 位 `sint` |
| 移位、打包与转换 | `sar` 复制最高位；`slice`、`cat` 显式布局 | `sar`、`shl` 保留类型；`slice`、`cat` 返回 `uint`。用 `as_sint` 和 `as_uint` 重解等宽位型，不能借此改宽或转换无位宽常量 |
| 状态与端口 | 在 `uint` 存储边界显式说明补码约定 | 支持 `sint` 寄存器、局部记录、纯函数和接口字段。RAM 读写仍用 `uint`，两侧显式重解 |

探针按现有仿真宽度预算限制单个有符号值至 1,048,576 位。验证样本最大 129 位输入，不代表任意宽度的硬件成本。两种引擎的范围见下方实测。

## 同样的行为，哪些写法增加逻辑

[公开判据](../experiments/stage95/signed/README.md)于 `d020af04` 登记。[逐项输入与综合结果](measurements/stage-95/signed/hardware.json)比较现有显式、现有加库和原生探针三种写法。控制器每种运行 75,120 组。1、3 位穷举两个输入、两位增益和全部 256 个移位量，17、65、129 位抽边界。解释器、双 RTL 直接回放及四种输出综合后均逐项符合整数预期。下表为 Yosys 0.52 `synth -flatten -noabc` 后的组合单元，前三路计数相同，斜线后为直接门级 RTLIL。

| 输入宽度 | 显式 | 普通 Xumi 库 | 首版探针 | 探针仅将正数判断换成显式 |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 22 / 15 | 25 / 18 | 24 / 19 | 21 / 17 |
| 3 | 76 / 59 | 81 / 64 | 79 / 64 | 74 / 60 |
| 17 | 548 / 392 | 567 / 411 | 565 / 411 | 546 / 393 |
| 65 | 2,340 / 1,666 | 2,407 / 1,733 | 2,405 / 1,733 | 2,338 / 1,667 |
| 129 | 4,701 / 3,328 | 4,832 / 3,459 | 4,830 / 3,459 | 4,699 / 3,329 |

[单项替换](../experiments/stage95/signed/cost.py)只把 `scaled.result > 0` 改成开头的符号和非零检查。129 位时减少 131 / 130 个单元。原比较走通用大小比较器，显式版只需读取符号和判零。五档四种输出共 [20 项 SAT 证明](measurements/stage-95/signed/cost.json)覆盖每个可能的二态乘积编码，仅证明两段判断等价。

[两档乘加](../experiments/stage94/README.md)每种写法各 512 拍，检查停顿、无效数据、复位及首次复位后的沿前和沿后。三者总单元一致，5 位一级为 194 / 119，含 8 个触发器；9 位两级为 579 / 352，含 24 个触发器。符号扩展全积的高位即使误补零，两档也都检不出来，原因是取出的最高位 `S + W + 1` 小于 `2 * W`。改在乘法前把一侧零扩展，三种写法都在第 7、8 拍分别把 4 算成 124、16 算成 2,032。有效位晚一个使能沿时，首差在第 2、3 拍。首拍按 1 计。[注错记录](measurements/stage-95/signed/faults.json)保留这组漏检。

另测三档量化共 2,052 组。原 [WordOps](../experiments/stage91/types/WordOps.xum) 的 1,344 组和原始签名、映射及四份输出未变，456 组负积仍按位型大于零。可选 ORC 用冻结探针显式请求，1、3、17、65 位控制和两档乘加共 73,868 组通过。129 位控制在子模块端口以 `E_TARGET` 拒绝，超过 ORC 单值 128 位上限，解释器可用。并发功能回放不用于评判速度或物理时序。

## 端口、状态和故障恢复

- [接口工程](../experiments/stage95/signed/typed/Boundary.xum)的 1、3、65、129 位配置都保留局部记录、方向、符号和打包顺序。10 ns 上升沿时钟的输出预算为 −0.3 至 1.6 ns，位宽与特化一致。这里只检查约束，没有运行 STA。
- [单字 RAM](../experiments/stage95/signed/typed/Memory.xum)把未写位引入输入。27 种三态位型配 8 种阈值，每个确定位与所有补全一致。解释器的 `>` 和 `<=` 各有 89 次在数学结果确定时仍输出未知，不应依赖未知输入时的比较结果。修订后另验[二态写读与复位](../experiments/stage95/signed/review/storage.py)，33 拍、65 个观察点，解释器和四种硬件输出综合前后通过。未测器件 RAM 映射。
- [12 项错误编辑](../experiments/stage95/signed/faults.py)核对位置、原词和错误码，逐次恢复原文件，再把参数改为 1、65、129 并切回 3。常驻与干净构建的诊断、IR、签名、四种硬件输出及两类映射相同。
- [独立几何题](../experiments/stage95/signed/hold/README.md)在 `50a977f8` 登记，首版探针首次迁移通过 1,024 组。误用 `umul` 可在编译时拒绝，同类型坐标轴互换仍要看行为。两版硬件成本相同。
- [配对修改](../experiments/stage95/signed/edit/README.md)于 `c50f2dcf` 登记。两份首稿都把 `let` 写在固定的第一条 `drive` 之后，均为 0/1。各改一次后均通过 6,592 组。修复稿的显式版有 20 处 `bit_at`，补码版无需取位。这一题不足以判断开发效率。

## 哪些反例改变了收录决定

[修订复测](measurements/stage-95/signed/review.json)保留以下首次失败与处置。

1. 名为 `sint` 的局部记录曾绕过接口字段限制，作为普通 `uint` 传出。按解析后的类型检查，现于 [3:32](../experiments/stage95/signed/review/Interface.xum#L3) 拒绝。未引入有符号类型的[旧模块](../experiments/stage95/signed/plain/Names.xum)仍可声明同名记录和转换同名函数，八组结果和输出保持原意。首次显式使用 `sint[W]` 前应将同名函数及调用改名，[冲突例](../experiments/stage95/signed/review/Ambiguous.xum#L2)在声明处报 `E_NAME`，避免将返回常零的用户函数误当作位型转换。
2. 连续宽加曾在每级重复打印取符号和取值的子表达式。现在为复合操作数只建一条有来源的线。以相对路径 `Chain10.xum` 输出，十级 SV 从 43,158 降到 1,316 字节；64 级 8,437 字节。七档均穷举三位输入，复核生成线、驱动位置及四格式硬件。另 11 档正常工程的四份硬件输出和双映射与冻结探针逐字节相同。
3. 原探针生成的有符号 IR 仍标为 v1，旧范围工具按无符号检查，三位宽加 64 组误报 28 次溢出。修订版的有符号定义、工程图与签名分别标为 `xumi-signed-ir-probe`、`xumi-signed-project-probe`、`xumi-signed-signature-probe`。原工具会拒绝新格式。仅用[配套工具](../experiments/stage95/signed/tools.patch)和[修订层](../experiments/stage95/signed/review/revision.patch)检查，宽加结果为 −8…6，无溢出，三位回绕仍检出 16 次。另测 324 组记录编解码。普通旧工程继续输出 v1。

重新考虑收录的条件是新准入规则经过独立迁移和修改，且类型格式、已有工具及命名冲突有共同的稳定约定。[复测入口](../experiments/stage95/signed/README.md#复测)区分冻结探针、修订探针与普通工程。
