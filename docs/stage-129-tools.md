# 第 129 阶段　用 xumi process 保留可重跑的外部工具记录

Yosys 退出码为零，但这次真的导出了网表吗？让 `xumi process run` 只带指定输入进入空目录，声明这次必须产出的文件。检查通过后，`publish` 才把产物放进新目录。缩位和精度问题见 [xumi ranges](stage-129-ranges.md)。

## 导出、核对、交付

在 Linux 上从仓库根运行。示例显式选用本机 Yosys，其他命令不需要它。

```sh
xumi=target/release/xumi
work=$(mktemp -d)
"$xumi" examples/adder/next.xum --emit v -o "$work/design.v"
"$xumi" process run --records "$work/records" --directory "$work" \
  --input design.v --output net.json --timeout 30 -- \
  "$(command -v yosys)" -q -p \
  'read_verilog design.v; hierarchy -check -top Adder; check -assert; write_json net.json'
"$xumi" process verify "$work"/records/attempt-*
"$xumi" process publish "$work"/records/attempt-* "$work/delivery"
```

这里使用只有一次运行的新目录。后续操作直接用 JSON 的 `record` 字段选择那次记录。去掉 `write_json net.json` 再运行，即使输入目录已有同名旧文件，仍返回 `missing_output`。首次交付保持原样；`publish` 不覆盖已有目录。

- `--` 后是受信工具文件路径和独立参数。工具路径及 `--runtime-file PATH` 相对于调用者解析，不查 PATH；`--directory` 仅指定从哪里取输入，默认当前目录。工具在自己的 `work/` 内启动，标准输入关闭。
- `--input NAME` 和 `--output NAME` 可重复，必须是各不相同的本地文件名。记录的 `inputs/` 保存执行前的字节，工具拿到另一份副本。工作目录隔离不限制工具读取其他主机路径。只运行自己信任的工具、参数和记录。
- `--expected-stdout 'PASS 3'` 比较去掉首尾空白后的全部标准输出。即使最后一行是 `PASS`，日志中的 `ERROR:`、`FATAL:`、`syntax error`、`%Error:` 或 `%Error-NAME:` 仍会让命令失败。两个日志都检查，包括带行列前缀的诊断。
- `--runtime-file` 可重复，为 VPI 插件等额外依赖记录内容。工具、输入快照和已声明依赖按 SHA-256 核对；未声明的动态库及环境不随记录归档。`--sample-resources` 采样直接子进程的栈映射和软限额，另记子进程峰值 RSS。快速退出可能没有栈样本。
- `--timeout` 以秒计，默认 30，可用小数。需要可读的 Linux procfs；驱动单独建立会话，超时或取消时结束其进程组，并回收被遗留或另起会话的后代。

## 判断失败

`run` 和 `replay` 打印 JSON。只有 `status=ok` 返回 0，表示声明的进程和产物检查通过。电路正确性仍由测试台、独立预期或专用验证入口判断。非法参数、证据变动等在标准错误返回 `E_PROCESS`，退出码为 1。

| 状态 | 先查什么 |
| --- | --- |
| `diagnostic` | `diagnostic` 给出识别到的错误行；先查标准错误，再查标准输出 |
| `launch_error`、`exit_error` | 启动错误、普通非零退出与对应日志。单独 `exit(139)` 仍是普通退出 |
| `signal` | 直接子进程的 `returncode` 为负数。使用 `--time-report cost --output cost -- /usr/bin/time -f %M -o cost TOOL ...` 时，只有报告与退出码互相印证才认定被包装的工具收到信号 |
| `timeout`、`cancelled`、`orphan` | 分别检查时限、中断信号和被收回的子进程。`SIGKILL` 清理超时进程不改变超时结论 |
| `dependency_error` | 外部依赖缺失或执行期间发生变化。缺项时保持 `returncode=null`，不启动工具 |
| `missing_output` | 缺文件、空文件、符号链接或要求比较的标准输出为空 |
| `invalid_output` | `stdout_mismatch` 给出预期和实际文本的前 512 个字符；原文可在 `stdout` 复核 |

## 从原始输入重跑

```sh
"$xumi" process replay "$work"/records/attempt-* --timeout 60
```

每次重跑在同级建立新目录，`replay_of` 关联原记录。只允许调整时限。读取的是保存的输入快照，不是编辑后的现场文件。更换可执行文件、改输入或换预期，请用 `run` 发起新请求。

原生记录保留 `request.json`、`observation.json`、`result.json`、`stdout` 和 `stderr`，用 `inventory.json` 检查这些证据是否变化。`verify` 检查成功记录和可交付文件；`publish` 核对实际副本后一次移入新目录。`replay` 不用旧工作目录里的输出。[第 16 阶段](stage-16-process.md)的受信 Python 记录也能重跑，但没有完整日志清单，先重跑生成原生记录再交付。编译或仿真故障的 `--replay-bundle` 不执行外部命令，两种记录不可互换。

[隔离复验](../experiments/stage129tools/README.md)使用 Yosys 0.52、Icarus 12.0。对同一个八位加法器，255 + 1 + 进位 1 的九位结果为 257。预期写成 256 时 vvp 同时输出 `ERROR` 和 `PASS`，退出码仍是 0，原生入口判为 `diagnostic`；修正为 257 后通过。另验旧网表、超时后同输入重跑、GNU time 包装的信号 15，以及新旧记录双向重跑。
