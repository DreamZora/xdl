# 对比未保存的硬件改动

从仓库根启动编辑器服务。需要 Python 3.11+ 和含 `diff` 的开发版 Rust 编译器；测试客户端的命令见下方。

```sh
cargo build --release --locked --bin xumi
python3 -m xumi_tools editor lsp --compiler target/release/xumi \
  --compiler-session persistent --project experiments/stage124/ports/xumi.toml
```

客户端按 LSP stdio 帧发送 `initialize`、`initialized`、`textDocument/didOpen`。打开 [sample_stage.xum](ports/sample_stage.xum)，版本 1。在 `capabilities.experimental.xumiHardwareDiff` 下查看两个请求名。以下示例只列消息体，URI 须换成本地绝对文件 URI。固定一份已经通过检查的工作区，**不会覆盖磁盘**：

```json
{"jsonrpc":"2.0","id":1,"method":"xumi/hardwareBaseline","params":{"textDocument":{"uri":"file:///work/sample_stage.xum","version":1}}}
```

保留返回的 `result.baseline`。在 `sample` 后面再加一级寄存器 `delayed`，改用它驱动 q。通过正常的 `textDocument/didChange` 通知版本 2，等待诊断后请求差异：

```json
{"jsonrpc":"2.0","id":2,"method":"xumi/hardwareDiff","params":{"textDocument":{"uri":"file:///work/sample_stage.xum","version":2},"baseline":"粘贴第一步返回的令牌"}}
```

- `status: ok` 返回 `diff`（原生 `xumi-diff-v1`）、`edit` 和 `diagnostics`。两组位置的 `source` 都是原文件路径；`location` 是编辑器 URI 和 UTF-16 范围。旧侧行列属于固定基线，跳转当前文档要用新侧。计数描述硬件结构，不是 LUT 或器件时序。
- `edit.rebuilt` 与 `edit.reused` 来自该次实际工作区检查，是否能跨编辑复用取决于会话模式。差异请求在临时目录中对两个快照单独执行 `xumi diff`，不将其计为增量编译。
- `status: invalid` 时只取诊断，不复用上一个成功结果。修好再请求同一令牌；回退到原电路时 `diff.changed` 为 false。
- 每个服务只保留一个基线。基线选中的文件必须属于唯一的检查组。重新固定、关闭成员文件、版本不符、磁盘源码或镜像变化、清单或锁变化以及有效输入集合改变都会使旧比较不可用（`-32801`）。清单配置变化后重启服务。客户端在应用回复前要对照 `versions` 检查所有打开的成员，基线版本另在 `baselineVersions`。

## 从工程根复测

```sh
XUMI_EDITOR_COMPILER=target/release/xumi python3 -m unittest -v experiments.stage124.test_impact
```

[实际 LSP 客户端](test_impact.py)使用临时工程和真实编译器。项目顶层 W=7，两个实例共用一个定义；各插一级，状态从 14 位变为 28 位，left 和 right 延迟从 1 拍增至 2 拍，busy 保持组合输出。另验未保存文件、相对定位、库根、镜像与陈旧令牌。

核对上面读数工程的实际硬件代价，另需 Yosys、Icarus Verilog 和 vvp：

```sh
XUMI_EDITOR_COMPILER=target/release/xumi python3 -m experiments.stage124 >target/readout.json
cmp experiments/stage124/results.json target/readout.json
```

此回放分别将两个版本的相同文本交给独立 CLI，运行 259 拍、五次复位。对照预期取自各自的历史队列，组合输出只看当前输入。除了解释器，SV 与 Yosys 通用综合后网表都用同一套引脚预期核对。使用 Icarus 12.0、Yosys 0.52；综合策略或工具版本变化可能使成本不同。
