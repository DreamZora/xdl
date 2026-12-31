# 显式锁定和运行扩展包

要把工程的运行方式交给另一位用户，把清单、模型和独立预期登记在包里。使用者显式给出包目录、工程输入和所信任的工具路径。只检查清单、制锁、编译或解释时不会执行任务。[物理叶绑定](stage-133-bind.md)使用同一套包和锁，也可以独立运行。

## 先看包，再授权一项操作

从仓库根试用[两位掩码电路](../experiments/stage133packages/mask.xum)。`W=2`、`M=1` 时只翻转最低位。[包](../experiments/stage133packages/recipe/package.toml)有两种检查：`check` 生成 Verilog，并将解释结果与已知轨迹逐字节对照；`rtl` 用 Icarus 编译刚生成的 Verilog，再把仿真结果和[四行真值表](../experiments/stage133packages/recipe/truth.txt)比较。

```sh
xumi=target/release/xumi
example=experiments/stage133packages
run=$(mktemp -d)
set -- extensions --extension "$example/recipe"
"$xumi" "$@" --write-lock "$run/packages.lock"

# 审阅 package.toml、实际工具和输入后，再指定 --trust。
set -- "$@" --locked "$run/packages.lock" --trust --input "source=$example/mask.xum"
"$xumi" "$@" --run lab.mask:check --out "$run/logic" \
    --input "trace=$example/expected.jsonl" -P M=1
"$xumi" "$@" --run lab.mask:rtl --out "$run/rtl" \
    --tool "iverilog=$(command -v iverilog)" --tool "vvp=$(command -v vvp)"
```

`--write-lock` 只新建，不能与 `--locked` 或 `--run` 并用。不带任务时输出的是包锁。首次运行须给出 `--run`、`--trust` 和一个不存在的 `--out` 目录。`--locked` 可选；需要固定包内容时应在审阅过的包上先制锁。运行成功后标准输出与 `--out` 下的 `task.json` 内容相同。`xumi-task-v1` 记录所选任务、闭包锁、工具路径与摘要、输入与摘要、参数、各步实际参数和声明产物的摘要。程序失败时将原因写到标准错误，修复后可以复用原输出路径。

要检验已有交付，保留原命令、输入和目录，加 `--check`。程序从**当前审阅过的包**读取命令，核对旧记录和文件，在同级临时目录重建并比较。成功返回 `verified: true`，不覆盖原件。换过工具、任务、参数或数据，以及记录含重复键或产物被替换，均会失败。旧记录缺少工具摘要时，用新目录重新建立基线。

## 一个清单只用一种任务合同

- 旧 `schema = 1` 的 `[tools]` 仍按登记的 Python 文件校验。全旧闭包保持 `xumi-extensions-v1` 编码，可读[此前生成的锁](stage-55.md#55a-与-55b-的可重现输入)。原生入口即使收到 `--trust` 也拒绝运行旧脚本（`E_LEGACY`）。历史复测保留相应旧包和旧入口。
- 新 `schema = 2` 使用 `[tasks]`，不能混入 `[tools]`。同一依赖闭包允许两种包并存。只要有一个新版包，锁即为 `xumi-extensions-v2`，每个包另记 `schema` 和可执行的 `tasks` 名称。换清单需重新审阅和制锁；验锁不改写任何版本。两版共用 `xumi --extension DIR --emit extension-lock` 和 `--extension-lock FILE`。
- `--extension DIR` 可以重复。只有显式根包可通过 `--run 包名:任务名` 调用。依赖包的任务不会获得执行权限；需要它时要再显式指定为根。任务表可设 `alias = "checkmask"`，作为 `--run checkmask` 的简称；多根同名时要求使用全名。
- 包锁覆盖清单、文件、相对位置和依赖关系，**不锁定外部工具安装及工程输入**。固定外部模型可在 `[tasks.replay.sha256]` 声明 `model = "…"`，以 64 个小写十六进制字符指定 `--input model=FILE` 必须匹配的 SHA-256。

## 声明步骤和输入

```toml
[[tasks.rtl.steps]]
tool = "iverilog"
args = ["-g2005", "-s", "Test", "-o", "run.vvp", "design.v", "${file.bench}"]
outputs = ["run.vvp"]

[[tasks.rtl.steps]]
tool = "vvp"
args = ["-N", "run.vvp"]
stdout = "trace.txt"
expect = "${file.truth}"
```

各步在同一个新建的临时目录中顺序执行，上一阶段生成的 `design.v` 可直接按相对路径读取。`args` 的每个元素都是一个独立参数，不经 shell 拆分；包含空格的路径应独占一个参数。嵌入字符串的替换值只允许 ASCII 字母、数字及 `._/+-`。如果 EDA 配置需要环境变量，在步骤的 `env` 表中声明以 `XUMI_TASK_` 开头的全大写名字。

| 清单引用 | 提供方 |
| --- | --- |
| `${file.bench}` | 当前包 `[files]` 里的文件 ID，沿用包内路径和锁检查 |
| `${input.source}` | 调用者 `--input source=FILE`。普通文件参数按调用者的工作目录解析 |
| `${tool.yosys}` | 调用者 `--tool yosys=PROGRAM`，例如把同一工具交给 `xumi mapping` |
| `${param.seed}` | 调用者 `--param seed=41`，可在任务 `defaults` 表给非负整数缺省值 |
| `${param.top}` | 任务声明 `identifiers = { top = "tb" }`，调用者用 `--param top=bench` 改顶层。标识符仅可单独占用一个参数，不能选取 Xumi 子命令 |

任务可在 `optional_inputs` 中把输入名映射到包内文件 ID。例如[布线包](../extensions/ice40/product_native/package.toml)的 `target = "default_target"` 表示未传 `--input target=FILE` 时读取包锁覆盖的默认工程，而不搜索本机目录。

含进程地址的 Icarus 中间产物、记录耗时的日志等不可逐字节复现。包可以用 `transient` 明列这类已声明产物。`--check` 仍核对其原件与原记录，但不要求新进程重建的字节相同。至少须有一件可复现的产物，例如[两种方言的输出轨迹](stage-135-packages.md#保留冷启动差异)。

`tool = "xumi"` 调用同一程序，不接受替换，不能转调 `extensions` 或 `process`。需要转发用户工程参数或模块时，在相应的 `xumi` 步骤分别声明 `parameters = true` 和 `libraries = true`，用户即可重复传 `-P NAME=VALUE` 和 `--lib FILE`。任务级 `data = true` 允许 `--data FILE` 按文件名复制额外激励，例如 `$readmemh` 的数据；不得与其他数据或声明产物重名。

其他 `tool` 仅接受调用者逐个指定的原生程序。任务宿主不从 `PATH` 搜索，不将包成员当可执行程序，也不提供脚本解释器。外部工具可以解释自己的配置、读取文件并产生副作用；只运行已审阅的任务和受信工具。Linux 进程监督需要 procfs 和 `/dev/null`，默认每步上限 120 秒，可用 `--timeout 秒数` 修改。它不提供不受信代码的安全隔离。

## 判错与恢复

1. 启动前一次解析全部步骤。缺任务、引用未登记的包文件、缺少或多传参数、工具不存在、锁有变化，都不会先执行一半再报错。
2. `outputs` 的相对路径必须是这一步新生成的非空普通文件，`stdout` 另存标准输出。`contains = { "design.v" = ["module Mask("] }` 只能查本步声明的文件；结构存在不能证明硬件行为。`expect` 引用非空文件，与标准输出逐字节比较，报告首个不同行号和字节位置。
3. 每步结束即使工具失败也复核包、外部输入和复制的数据；发现变化报 `E_CHANGED`。交付前还会检查后续步骤没有改写已声明的产物。全部通过才将新目录发布到 `--out`。
4. [隔离验收](../experiments/stage133packages/README.md)对照旧锁与新版锁，验证解释器输入 3、结果 2；把异或改成或后，Icarus 第 2 行检出 `01 -> 01` 与预期 `01 -> 00` 的差异。恢复后四行全部通过。这个小例验证任务宿主，不替代各器件包的实际回放。
