# 86d、87d 和 88d 联合正确性检查

在三组独立静态程序以外，另用 `4332b874` 的全新副本。先按 88d 重建包含 88b 核验的生成器。核对 87d 的工程与十进制解码改动、86d 的两份源码分别符合登记摘要。两个补丁都向 Project 增加状态，显式合并 87d 的三处插入。完整快照命中继续保留上次已发布的组合摘要。未命中时只有检查成功才一起更新摘要、参数和库绑定。每次仿真从自己的初态执行。

- 对照 [87d](../stage87cold/) 已冻结的 96 步常驻及干净构建、受控拒绝、错锁和修复。对照 [86d](../stage86bounded/) 的两项整机持续修改，逐步验证热构建、干净构建、CLI 与原产物。
- 以公开的 [SerialPort](../stage86accept/) 复测多包工程、编辑器三种进程模式、首差和错误恢复。对照三种激励的 10,101 拍、四种输出和实际映射。检查证据中的程序和工具身份，行为、锁与硬件结果应与既有记录一致。原有独立作答只计一次。
- 登记在联合回放前。性能与峰值仍分组判定，无合并加速主张。本次检查不能将未达到独立判据的试验放进默认程序或改写旧归档。

## 第二份程序

[87d 原版](../stage87cold/bindings.py)的整张库表复制在大量键下触发峰值上限。[首份联合程序](joint.json)保留作功能对照，不能扩大试用。第二份只换为[受限条件](../stage87cold/bounded/reuse.patch)的版本，显式绑定或部分参数覆盖仍走常规路径，避免在项目中重复持有两张映射。冻结[联合源码与程序身份](bounded.json)，两版执行上面的同一组正确性检查。

## 第一次联合验证的差异

首次联合验证在首份程序的 SerialPort `sequence` 停止。原始项目、修改版、关闭服务位三处 `project.build` 摘要不同。其余修改、诊断与锁记录逐字段相同。构建报告会记入 `compiler_sha256`，每个单元的缓存键还依赖编译器摘要。因此即使所有输出相同，不同程序的整份报告也必须可区分。

新增[身份核对](identity.py)。对两份工程快照各使用一份空缓存，先后用 RC2、联合程序、RC2、联合程序完整构建。前两次都必须重新编译，后两次各自复用。用单元名、编译输入记录、目标、实际程序摘要和事件模式按工程键格式独立重算，逐一核对，再比较其余所有字段。对照原始报告摘要、实际报告摘要、三份单元的全部签名和产物散列、四次构建的实体内容和锁。身份不符、不同程序命中对方缓存或遗漏任何产物都失败。

## 从仓库根复测

沿用 [86d 的构建依赖](../stage86bounded/README.md#从仓库根复测)，另需 Icarus、Yosys。预备未修改的 RC2 实包程序及全新目录，第一版只用于重现已知问题。先核对两个合并结果的全部 Rust 源码、可执行文件和三个独立实验的原始证据，然后执行联合功能对照。

```sh
python3 -m experiments.stage86joint.build target/joint-first --revision first
python3 -m experiments.stage86joint.build target/joint-current
python3 -m experiments.stage86joint --first target/joint-first --bounded target/joint-current \
  --compiler target/p83build/one/dist/kit/xdl --out target/joint.json.gz
cmp target/joint.json.gz experiments/stage86joint/results.json.gz
```

离线复算用 `python3 -m experiments.stage86joint`。身份差异检查用 `python3 -m unittest discover -s experiments/stage86joint -t .`。按 [SerialPort 源任务](../stage86accept/)的口径检查每份未保存更改、修改后再撤销和三条硬件轨迹。两次运行引用同一题目。
