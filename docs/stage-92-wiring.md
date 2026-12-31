# 第 92 阶段　同宽接线的工程检查

宽度和类型一致只能说明一条连接能承载这份数据。[第 91 阶段的流水线](../experiments/stage91/composition/fixture/Top.xum)中，镜像级的 `b.ready` 必须由 `dst.ready` 控制。误接 `src.valid` 仍能编译，停顿时会覆盖镜像数据。工程可以独立指定端点和预期来源，交给[接线工具](../xumi_tools/wiring/check.py)核对。编译器保持原有类型规则，工具也不根据 `ready`、`valid` 等名字猜测协议。

## 一份最小合同

在工程里保存下面的 JSON。每条检查按顺序写端口角色、展开后的位宽和调用方作用域内的预期表达式。

```json
{
  "top": "Top",
  "checks": {
    "Top.mirror.b.ready": ["input", 1, "dst.ready"],
    "Top.u[1].a.valid": ["input", 1, "v[1]"]
  }
}
```

从仓库根可以直接使用[完整合同](../experiments/stage92/wiring/pipeline.json)。它为 `N=3,W=3` 指定 4 个实例路径和 16 个端点，其中 `Top.mirror` 的每个端口都必须出现。

```sh
d=experiments/stage91/composition/fixture
python3 -m xumi_tools wiring check experiments/stage92/wiring/pipeline.json \
  "$d/Top.xum" --library-root "$d/blocks" --library-root "$d/storage" \
  -P W=3 -P N=3 --compiler target/release/xumi
```

- 可重复传入 `--library-root`，工程入口、两个库清单与两个实现共 5 份文件由编译器解析。保留 `--lib` 和 `--library KEY=FILE`。先用 `--emit sources` 核对指定库的来源，再把参数和镜像传给 IR 与 RTL 映射的两次展开。编译前后和映射里的源码摘要必须一致。成功时每条超出 `@verified` 的提示只在标准错误输出一次。
- 按实例路径和编译器给出的接口字段身份解析 `a.valid` 等端点。允许 `u[1]` 和 `cell_value[1][0]` 这样的实际坐标。保留展开后的内部名称，同一端点的两种写法不能重复登记。校对 IR 和映射里的方向、位宽、绑定、引用以及源码位置。一般表达式与 `complete` 的含义见[原合同](stage-12d.md)。
- 成功时标准输出为 JSON，包含声明、接口字段、实参绑定、表达式与引用位置。错接时退出码为 1，标准错误给出 `E_WIRING`。例如把第 17 行的 `b.ready=dst.ready` 改成 `b.ready=src.valid`，会定位到 `Top.mirror.b.ready` 的实参 `Top.xum:17:76-81`，并列出预期的 `Top.dst.ready` 和实际的 `Top.src.valid` 各自的声明与字段位置。

## 如何表达有意改接

[Route](../experiments/stage92/wiring/Route.xum) 的 `left` 和 `right` 共用同一个 4 位 `Word` 定义。默认[工程合同](../experiments/stage92/wiring/route.json)要求 `Route.saved.d` 接 `right`。另一种配置允许接 `left` 时，该配置单独写 `"Route.saved.d": ["input", 4, "left"]`，同时更新功能预期。两种配置互换合同均被拒绝。无需对整类同宽连接关闭检查。

[回放](../experiments/stage92/wiring/__main__.py)对两种配置分别从 IR 核对类型、从映射核对 `saved.d` 的实际来源，重新导出 Verilog 与 SystemVerilog 并执行 `--verify-map`、`--verify-sv`、`--verify-v`。正反切换均拒绝旧映射。日常 `wiring check` 只核对本次展开，已有 RTL 文件的核验需另用[映射验证命令](stage-rtl-map.md)。

## 检查边界与复测

| 工程 | 通过编译的改动 | 接线合同 | 独立解释执行首差 |
| --- | --- | --- | --- |
| 流水线 | 镜像 `b.ready` 接 `src.valid` | 拒绝 | 第 3 拍沿后，镜像预期 13，实得 10 |
| 流水线 | 生成级 `b.ready` 接 `v[i]` | 拒绝 | 第 3 拍沿前，`src_ready` 预期 0，实得 1 |
| 流水线 | 生成级 `a.valid` 接 `src.valid` | 拒绝 | 第 2 拍沿后，`dst_valid` 预期 0，实得 1 |
| UART | 队列 `ready_out` 接 `finish` | 拒绝 | 第 3 拍沿后，`ready_in` 预期 1，实得 0 |
| UART | 队列 `valid_in` 接 `take` | 拒绝 | 33 拍短测没有暴露该错接 |
| Route | `d` 从 `right` 改为 `left` | 默认合同拒绝 | 第 2 拍沿后，`q` 预期 14，实得 9 |
| UART | 计时条件从 `DIV - 1` 改为 `DIV - 2` | 三个指定端点均符合 | 第 21 拍沿后，`tx` 预期 0，实得 1 |

另有三次合法重排，分别调整流水线的实参、接口字段和 Route 的实参，接线与逐拍结果均通过。全部 10 次编辑恢复后，要求同路径下的完整检查报告与原版相同，并重新回放原始向量。每个工程的向量数分别为 15、33、2。以上均为公开回归，只覆盖合同指定的连接和向量触达的行为。漏写的意图、错误的合同与协议活性仍需独立判据。

用 Python 3.10+ 标准库和默认 release 从仓库根复测。单测会对照[逐项结果](../experiments/stage92/wiring/results.json)，并故意篡改映射中的接口字段和引脚引用来验证拒绝路径。

```sh
cargo build --release --locked
python3 -m experiments.stage92.wiring --compiler target/release/xumi
python3 -m unittest discover -s experiments/stage92/wiring -t .
python3 -m unittest discover -s experiments/stage12d -t .
python3 -m unittest discover -s experiments/stage21 -t .
python3 -m unittest discover -s experiments/stage47b -t .
```
