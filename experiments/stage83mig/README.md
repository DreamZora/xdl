# 第 83 阶段的迁移与库复验

[90a](../../docs/stage-90a.md) 修改外置编辑器后，原检查把当前工作区的文件当作 RC2 的输入，导致历史重放误报 `F51 drift`。现在按[两份冻结修订及其源码摘要](__init__.py)分别检查实际归档和历史报告。可用 `git show "$rev:xdl_tools/editor/diagnostics.py" | sha256sum` 核对每版。两份历史编辑器与两份静态程序的四次交叉重放均匹配原记录，新的多包行为由开发版测试单独验收。

先准备 [RC2 两份独立安装](../stage83build/)中的第一份及当初解包的预览和 RC1。验收使用完整历史、Python 3.11+、Icarus、Yosys、LLVM 21、readelf 和非特权 Linux x86-64 用户。证据精确比较还需与 [78](../../docs/stage-78.md) 一致的工具版本。三个安装均需可信，Python 工具仅从指定的源码修订运行。不要在性能窗口同时执行。

```sh
python3 -m experiments.stage83mig --preview "$preview/dist/kit/xdl" \
  --rc1 "$rc1/dist/kit/xdl" --candidate "$one" --revision "$rev" --out "$new"
python3 -m unittest discover -s experiments/stage83mig -t .
```

- 预览与 RC1 的版本、编译器、库及发布记录须与 76 的原件相等。RC2 以传入的完整提交号、外包、解包目录、F45 及 ORC 实物为准。RC1 和 RC2 的全部库文件仅允许 [XMaskMerge](../../stdlib/trial/XMaskMerge.xdl) 变化。逐项核对标准库、库样例和 45 个默认签名。对照临时工程或源码树时，所用库文件必须逐件与解包内容相同。
- 执行预览到 RC1、RC1 到 RC2 各自的基线、升级、新建、回退与旧程序副本恢复。每步重跑 [76](../stage76/) 的实际命令、错版错误包拒绝、七种外部故障和恢复。先核对清单及来源，再还原唯一允许改变的库文件指纹。原工程的显式依赖和锁不得改变。
- 用导入 std.bits 的工程单独检验仅换程序、迁移库、新建同配置、切回。锁不匹配时热构建和干净构建都须报 E_LOCK 并保持原件，显式更新后首事件应由 X 修正为 1，变化标志仍为 X。用旧、新两份实际编辑器源码分别启动 LSP，交叉搭配两版程序，验证 F51 的差异和对应源码位置。
- 旧 `trial.xdl` 索引只实例化 XStored 时仍须记录 XMaskMerge。先用旧掩码文件还原第 75 阶段的 `sources` 摘要，再只替换该项重算。带锁工程应拒绝变化，重制锁后再核对相同签名、双 RTL 和恢复。单独导入 std.flow 的工程应沿用原锁。
- 重跑 [75](../stage75/) 的 XStored 五组对照和十四个套件。替换 13、22 的参照为 [F47 修正后的实测](../stage78mask/)，其余保留原判据。重跑 [78](../stage78/) 的四组交叉反例及 [扩位](../stage80extend/) 和 [窄化](../stage80narrow/) 的各项对照。允许程序身份及实际版本号变化，不允许输入、故障首差、硬件开销或 FFT 结果意外变化。
- 分别用 RC1、RC2 静态程序直接读取各自包内 XExtend、XNarrow，另用 RC2 的 ORC 读取 RC2 库。对 8→11、16→19、9→8 和 13→8 共 74,496 个已知输入逐个检查所有端口和实际执行引擎。未知位与四种输出另按 80 的向量复验，不把这次穷举外推到其他参数或任意未知位。
- 运行输出写入新目录，涉及个人路径和临时目录的明细仅本地保留。离线检查验证已提交记录与各项判据的一致性，不能代替实际执行。

## 65×65 VVP 超时的专项复测

首轮 `stage46h.log` 末行必须是 `Products_A65_B65/group` 的 vvp 150 秒超时，且第一轮没有本套的成功报告。保留首轮目录。避开高负载，仍用原来的程序、激励、判定和超时，只将 46h 套件改为单任务运行。其他失败不能用此入口代替分析。下面的路径变量都取绝对路径，`$first` 是前述命令的 `--out`，`$build` 是[独立构建归档](../stage83build/README.md)，`$retry` 是新目录。

```sh
set -eu
mkdir "$retry"
(
  cd "$one/tree"
  python3 -m experiments.stage46h --compiler "$one/dist/kit/xdl" \
    --orc "$one/jit/release/xdl" --jobs 1 --json "$retry/stage46h.json" \
    > "$retry/stage46h.log" 2>&1
)
python3 -m experiments.stage83mig.recover --preview "$preview/dist/kit/xdl" \
  --rc1 "$rc1/dist/kit/xdl" --candidate "$one" --revision "$rev" \
  --first "$first" --serial "$retry/stage46h.json" --build "$build" --out "$retry/complete"
python3 -m experiments.stage83mig.audit "$retry/complete/results.json" "$build"
```

合并前按同版身份逐份核对其他十三个套件的完整 JSON、串行复测与各专项记录。首轮因异常未形成独立回执的 XStored 及 FFT 成本重新运行。最终输出分别记录初次错误与各套件摘要、合同和升级结果。
