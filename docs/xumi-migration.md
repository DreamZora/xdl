# 从 XDL 迁移到 Xumi（须弥）

先复制工程，在副本中一次性更新源码、引用和构建配置。GitHub 仓库已改名为 [DreamZora/xumi](https://github.com/DreamZora/xumi)。已有克隆可执行以下命令更新 HTTPS 远端，历史归档仍使用原名。

```sh
git remote set-url origin https://github.com/DreamZora/xumi.git
```

| 项目 | 原名 | 现名 |
| --- | --- | --- |
| 命令、Rust 包 | `xdl` | `xumi` |
| 源码、模板、时序约束 | `.xdl`、`.xdl.in`、`.xdlt` | `.xum`、`.xum.in`、`.xumt` |
| 工程清单、锁 | `xdl.toml`、`xdl.lock` | `xumi.toml`、`xumi.lock` |
| 构建环境变量 | `XDL`、`XDL_*` | `XUMI`、`XUMI_*` |
| 开发用 Python 包、技能 | `xdl_tools`、`$xdl` | `xumi_tools`、`$xumi` |

1. 改文件名后，同步修改清单、库索引、扩展包和脚本中的路径。无需为了改名而改动电路模块名。
2. 核对依赖来源和版本，再用 `xumi project xumi.toml --write-lock` 重建工程锁。扩展锁按原输入用 `--emit extension-lock` 重新生成。不要手改摘要。
3. 用 `xumi project xumi.toml --matrix` 复测多配置工程，核对输出和原设计的独立预期。仓库示例可按下列命令复验。

```sh
cargo build --release --locked
target/release/xumi project examples/xumi.toml --matrix
```

[新版 Xmake 插件](../integrations/xmake/README.md)使用 `@addon/xumi/build` 和 `@addon/xumi/project`。`XUMI` 可指定程序的绝对路径。编辑器客户端同步更新 `xumi/` 请求名；读取生成物的工具应按新输出核对 `xumi-` 格式标识、RTL 辅助名和源码位置，重新生成缓存及下游产物。

## 复现旧结果

`v0.1.0a1` 已重新发布为 Xumi。复现旧 XDL 发行物请取提交 `612db20c`；要查看改名前最后一份开发树，运行：

```sh
git worktree add --detach .worktrees/replay/xdl-before-xumi-7eaade15 7eaade1561958400400f575d9ec6ba538c078b1ab2cece05d7929679ddc88bf1
```

历史重放使用报告指定修订的程序、源码、清单和锁。封存答卷保留原始文件名和内容；[开发版复测](../experiments/holdout.py)在临时副本中转换后缀，不回写原件。README 图表显示现名，原测试的版本与提交以链接的报告为准。
