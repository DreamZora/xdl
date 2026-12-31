# 第 104 阶段　让工具保留有符号类型与源码位置

读取 `xumi --emit ir` 时，先看工程或模块的 `format`，再读每个定义及端口的 `type`。**不能从顶层版本推断所有子模块采用相同的数值类型。** 例如，三位和两位补码相乘得到 `sint[5]`，乘积经 `as_uint` 送入提取最高位的旧模块。工程为 `xumi-project-v2`，乘法模块是 `xumi-ir-v2`，提取位的模块仍是 `xumi-ir-v1`。

- [版本入口](../xumi_tools/ir.py)识别 `xumi-signature-v1/v2`、`xumi-ir-v1/v2` 与 `xumi-project-v1/v2`。这里的 v2 只表示签名或硬件图携带新的类型信息。`--session-v1`、源码清单及映射仍按各自格式读取。
- 仿真引脚、形式验证端口和打包值传递定宽位型。五位的 −1 传 31；只有解释为补码时才取 −1。记录编解码器保留字段的 `sint[W]`，整字用 `uint`，包括仅有一个 `sint[1]` 字段的记录。
- 工程可见性和镜像检查仍须遍历子定义。原先仅识别 `xumi-project-v1` 的分支会把新工程当作叶模块，跳过依赖检查。修改后在保留混合层次的同时，能拒绝来源不在工程中的子定义。
- 已有记录可能名为 `sint`。编辑器曾把 `struct sint` 与 `sint[3]` 的三个内建类型位置归到同一声明。现在重命名只触及记录声明、类型引用和构造调用。格式化 `x < -1` 时负号与数字相连，`W - 1` 仍是减法。

## 复测

工具变更见 `924f2daa`、`4997dd48`、`b80baecd`。用开发候选 `b2a5c61f` 的默认 release 验证。需要 Python 3.11+，在仓库根运行：

```sh
cargo build --release --locked --bin xumi
python3 -m unittest experiments.stage104tools.test_signed
```

[四个验收用例](../experiments/stage104tools/test_signed.py)直接读取编译器输出。对比 [uint](../experiments/stage95/signed/plain/multiply.xum) 和 [sint](../experiments/stage95/signed/typed/multiply.xum) 的签名、形式检查接口和叶模块绑定；在混合工程中核对库签名、资源清单、乘积位置、静态及事件追溯、编辑器跳转、未声明来源与未知版本拒绝。记录编解码穷举三档输入与原始字的笛卡尔积，分别通过 4、64、256 组。

另复测编辑、记录、源码库、映射、乘积追溯、资源、镜像与编辑协议的 67 个既有用例。两组共 71 项通过。这里验证的是工具读取和回写边界；形式接口检查不等同于求解器证明，逻辑绑定不代表物理原语通过验证。
