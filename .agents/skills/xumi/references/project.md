# 一个配置完成检查和交付

有工程清单时不要手抄参数、库、镜像、时序和测试。先选择根或一个 `[[config]]`，后续检查、导出和核验都带同一个选择。省略 `--config` 指原根，不是矩阵第一项。多时钟显式电平测试另加 `--events`；需要锁时带 `--locked`，外部包用 `--extension DIR`。

从技能目录用实际的 Xumi 程序绝对路径 `$x` 执行[反序示例](../assets/lanes/xumi.toml)：

```sh
p=assets/lanes/xumi.toml
out=$(mktemp -d)
"$x" project "$p" --config reversed --plan
"$x" project "$p" --config reversed --summary
"$x" project "$p" --config reversed --summary --emit sv --map -o "$out/lanes.sv"
"$x" project "$p" --config reversed --verify-map "$out/lanes.sv.map.json" --verify-sv "$out/lanes.sv"
"$x" export "$p" --config reversed --format v --out "$out/fixed"
"$x" export "$p" --config reversed --format v --out "$out/fixed" --check
```

- 看 `plan.design.params` 中的 `REVERSE=true`，`design.tests` 指向 `reverse.jsonl`。`--plan` 只列输入和可请求的产物，`status=not_run`。`--summary` 检查三行，沿后 q 分别应为 27、19、0，回执 `checked=3`、`after_values=3`。各次 `identity` 应一致，固定包读 `manifest.json` 的 `project.identity`。
- 联合输出必须给两个文件留出新路径；改用 Verilog 时把 `sv` 换成 `v`（包括 `--verify-v`）。仅需完整表时用 `--emit map`，还要字级及门级网表位置时用 `--emit netmap`。切到 `direct` 再核验反序表应报 `E_STALE_MAP`，不要用旧产物继续。
- 纯检查不生成 RTL。无根测试不能用 `--summary`；有测试时每行必须有完整预期。失败先看 `diagnostic.event` 和两处源位置，修复后从初始状态重放。锁不匹配先审查变更，不要自动改锁。

## 为同一电路选不同物理实现

在根清单的首个 `[[config]]` 前放公共档位。例外写在所选配置内：

```toml
[implementation]
opt = "area-2"

[[config]]
name = "fast"
implementation = { opt = "timing-3" }
```

每个档位由 `area`、`balanced` 或 `timing` 加 `-1`、`-2` 或 `-3` 组成。运行 `xumi project xumi.toml --config fast --plan`，核对顶层 `implementation.opt=timing-3`、`source=config` 和策略 `revision`。不选配置则为 `area-2`、`source=project`；两处都未写则沿用旧流程。

改档后先用 `--inputs` 核对拟议锁。确认变更再用原根 `xumi project xumi.toml --write-lock` 更新公共值和所有显式覆盖，用 `--matrix --locked` 验各项测试。矩阵比较的是展开电路，查实际资源和时序要按同一配置运行 [`implement`](implement.md)。

## 编辑器和常驻会话

`editor edit --project "$p" --config reversed --plan` 读取同一磁盘清单。去掉 `--plan` 取得草稿的 `snapshot`，不要把 `identity` 当编辑令牌。切换配置须重新取令牌。

`--session-v1` 逐行发送下列请求，读取响应的 `project` 或 `diagnostic`：

```jsonl
{"version":1,"top":"assets/lanes/xumi.toml","project":{"config":"reversed","plan":true}}
{"version":1,"top":"assets/lanes/xumi.toml","project":{"config":"reversed","summary":true}}
```

显式时钟用 `project.events=true`，不另传激励文件。若使用 Xmake，`@addon/xumi/project` 的 `{format="sv", map=true}` 生成一对文件；用 `set_values("xumi.config", "reversed")` 选配置。独立映射用 `format="map"` 或 `"netmap"`。
