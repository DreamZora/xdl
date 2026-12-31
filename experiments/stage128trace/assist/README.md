# 交换两个同宽输出

在此目录将 `xumi` 指向本次构建的绝对路径。先确认当前目录没有同名的报告和故障包。

```sh
"$xumi" assist top.xum --sim vectors.jsonl --capture fail.bundle > baseline.json  # 1
"$xumi" --replay-bundle fail.bundle                                              # 0
"$xumi" assist top.xum --sim vectors.jsonl --baseline baseline.json --replace top.xum=partial.xum  # 1
"$xumi" assist top.xum --sim vectors.jsonl --baseline baseline.json --replace top.xum=fix.xum      # 0
```

预期 `left=a`、`right=b`。第 1 拍两个输入一样，交换不改变结果；第 2 拍起每拍两个输出都错，共 6 处。第 2 拍 `left` 期望 2、实得 6，只差第 2 位。`partial.xum` 修好 `left`，却令第 1 拍的 `right` 从正确变成错误；原差异消除 4 处、保留 2 处、新增 1 处。只有 `fix.xum` 的 8 次观测都与预期相符。

## 核对工作区与镜像

从仓库根执行：

```sh
"$xumi" assist examples/storage/xumi.toml --events examples/storage/rom.jsonl --event 2 --path q
cargo test --locked --test assist_cli workspace_lock_and_image_scope_are_checked_for_the_draft
```

第一条直接从清单取得镜像 `CODE`：5 次观测都匹配，事件 2 的路径在 ROM 读口停止，`boundary.init.line` 为 3。第二条在临时目录中核对跨包草稿。子包 `table` 的 `DATA` 改用父包的 `CODE` 后，虽然字宽能容纳所有数据，仍因镜像越过包边界返回 `E_IMAGE`。
