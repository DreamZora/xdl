# 由外部构建器选择兼容的工程

以下示例把第三方依赖的获取和选版留在编译器外。包管理器交出两份带独立锁的目录，[构建脚本](build.sh)用 [project.toml](project.toml) 协商清单、锁、会话和诊断格式，检查两份工程后才安装。构建成功时，标准输出只有 SystemVerilog。失败时先读标准错误中的 `code` 和 `message`。

从仓库根执行，需要 POSIX shell、jq、当前的 `xumi`，准备示例另需本地 Git 标签 `legacy_v1.0.1` 和当前标准库。示例不下载依赖，也无需 Python。

```sh
set -eu
x=target/release/xumi
d=experiments/stage155
work=$(mktemp -d)
sh "$d/prepare.sh" "$work/pair"
old="$work/pair/old"
new="$work/pair/new"
"$x" project "$old/xumi.toml" --write-lock > "$work/old.json"
"$x" project "$new/xumi.toml" --write-lock > "$work/new.json"
sh "$d/build.sh" "$x" "$old" "$new" "$work/site" > "$work/LimitStage.sv"
"$x" compat rollback "$work/site"
"$x" project "$work/site/active/xumi.toml" --locked
```

[准备脚本](prepare.sh)取出 `legacy_v1.0.1` 的三组件库根、调用方和十拍激励。仅在临时副本中调整文件名和两个库索引里的后缀；这是用当前程序验证旧接口的迁移，不是旧发行版重建。新版用[小写组件调用方](../stage103/delivery/examples/std/LimitStage.xum)与当前根，保留相同的顶层 `LimitStage` 和激励。旧接口不是通过别名转接：两版分别使用 `XNarrow` 和 `narrow`，根与调用方要一起切换。换版时输入 128 饱和到 127，第 3 拍反压保持，第 4 拍接收负数且替换；第 8 拍复位取消旧项。十拍重放只证明这些样本。

## 单独检查扩展任务

从仓库根运行，沿用上述 `x`、`d` 和 `work`。外部程序还要确认当前包锁类型和任务的规范名称。只拿协商结果不会得到执行权限。

```sh
set -- --extension experiments/stage133packages/recipe
"$x" extensions "$@" --write-lock "$work/recipe.lock"
"$x" compat check "$d/tasks.toml" "$@" --extension-lock "$work/recipe.lock" \
    --task lab.mask:check
```

这里的 `resolved_tasks` 应为 `["lab.mask:check"]`。实际调用另按[扩展包说明](../../docs/stage-133-packages.md)审阅输入、工具并授权；`schema = 1` 的旧脚本可以验锁，不能启动。

## 按预登记判据复测

在 Linux x86-64 上从仓库根运行。宿主另需 Python 3.10+、bubblewrap、ldd 与启用用户命名空间的环境。先审阅[包内受信任务](../stage133packages/recipe/package.toml)：复测会执行 `lab.mask:check`，两步都只调用本次传入的 `xumi`。

```sh
python3 -m experiments.stage155 target/release/xumi
python3 -m experiments.stage155 target/static-orc/x86_64-unknown-linux-gnu/release/xumi --static
```

[验收器](__main__.py)先运行真实 CLI 和[外部构建示例](build.sh)，然后把迁移、搬移和撤销各自与原始输入对照。只有宿主使用 Git 取样、jq 解析和 Python 编排。隔离环境挂载工具、临时工程及其必需的运行库，不挂载源码仓库、Python 或包缓存，断网并清空环境变量。只有受信扩展任务另挂载 procfs 和设备节点。`--static` 要求无共享库依赖。

[独立判据](contract.md)包含两个同名顶层分别从新旧根编译、未选中库文件检查、声明无关文件排除、错版本及错根的会话恢复、第 2 拍错值与错误行号、坏锁和损坏缓存、无原工程路径的离线重建、旧工具拒绝和新任务重验。

同一入口还检查[四配置计数器](../stage153/control/README.md)。仅替换 `external` 配置下的首目标，默认构建仍可通过；错误版由 `compat check` 指出配置名，正确版随迁移保留专用模型和非规则激励。移走两套源目录后，分别在迁移版和回退版运行 `project --matrix --locked` 并核对 94、99、285、94 拍。见[接口和回退条件](../../docs/stage-155.md)。
