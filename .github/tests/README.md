# 在本地复现电路检查

在 Linux x86-64 仓库根运行。宿主需 Python 3.11+、bubblewrap、Icarus Verilog、vvp 和 Yosys，保留完整 Git 历史以读取独立引脚契约。Ubuntu 26.04 的软件包为 `bubblewrap iverilog yosys`。

```sh
cargo build --release --locked --bin xumi
x=target/release/xumi
python3 -B .github/tests/examples.py "$x"
sh .agents/skills/xumi/scripts/check-examples.sh "$x" stdlib
python3 -B -m experiments.stage5.check_extra --compiler "$x"
python3 -B -m experiments.stage8a.small --compiler "$x"
```

- [工程回放](examples.py)在宿主读取清单和核对执行计数。隔离环境仅有待测程序、系统运行库和只读的 `examples/`、`extensions/`、`stdlib/`；没有 Python、PATH 或网络。检查 Blink 的 `--map` 时另挂载临时输出目录，核对 RTL 字节、篡改拒绝与恢复。系统须允许 bubblewrap 创建用户命名空间。
- 自动发现[示例工程](../../examples/README.md)并运行全部配置；有同名锁则验锁。当前 70 个工程、181 种配置、15,762 行自检，另有两个包只编译。新增显式时钟工程时在脚本中登记事件模式。调整覆盖下限前先查清删掉的用例。
- [技能检查](../../.agents/skills/xumi/scripts/check-examples.sh)验证内联示例、八个工程、故障定位和恢复。可指定带 LLVM 的程序并在末尾加 `orc`。
- 后两条命令分别对照双 RTL 和两种直接网表。使用的是当前电路，原始设计只提供端口、时钟和状态预算。实际比对 14 个电路的 36 组配置及嵌套位宽探针。
- CI 还会运行[映射回读和行为对照](../../experiments/rtl_map/README.md#完整复测)，并用 `resources --verify-map` 核对深度为 3 的 RAM 的四路综合结果。跨修订[配对计时](../../experiments/rtl_map/README.md#复测联合生成耗时)只在手动指定基线时运行。

## 验证 Xmake 插件归档

在同一环境中另备 curl、tar 和 `libncurses6`。下列命令从指定提交打包，下载并核对固定版本的 Xmake 3.1.3 Linux x86-64 单文件程序，在断网沙箱中安装归档并运行测试：

```sh
out=$(mktemp -d)
python3 -B -m experiments.alpha addon HEAD "$out/xumi-xmake-addon.tar.gz"
.github/tests/xmake.sh target/release/xumi "$out/xumi-xmake-addon.tar.gz"
```

沙箱只挂载程序、运行库、解包后的插件和[测试目录](../../integrations/xmake/tests/)。不使用仓库中的插件副本、用户的 Xmake 注册表或 Python。检查多文件生成、同秒改动、库歧义、锁与向量失效、失败恢复、Blink 模板及事件回放。

## 在 Actions 中核对两套隔离程序

核对原生物理实现时用 `validation=pir` 检查 PIR、配置回读、两份真实器件子图和[整机压力](../../experiments/stage195/systems/README.md)。用 `physical-kits` 复验[两套解包程序](../../experiments/through197/kits/README.md)的技能、交接、时序与独立解码。用 `targets` 分开测量[无板卡任务](../targets/README.md#在-actions-运行)。`ai196` 仅在[独立题已开放](../../experiments/stage196ai/host/README.md)的固定分支上预检、评分。

手动选择 CI 的 `validation=kits`。两个独立运行器分别构建默认版与静态 LLVM 21 ORC 版，用[隔离验收](../../experiments/stage136delivery/README.md)实际执行解包程序、标准库、宽字和硬件回放。每个作业归档实际修订和验收记录，不发布程序。未选专项时仍运行标准 CI；PR 与 Release 的检查不因手动入口而省略。
