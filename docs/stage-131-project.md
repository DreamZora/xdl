# 从 xumi.toml 构建和测试工程

已有工程清单和锁可以直接交给同一个 `xumi`。例如，在[串口仲裁工程](../experiments/stage14/xumi.toml)中，`queue` 同时是根和 `serial` 的依赖。先单独构建 `serial`，再测整个工程：

```sh
xumi=target/release/xumi
app=experiments/stage14/xumi.toml
"$xumi" project "$app" --inputs --locked
"$xumi" project "$app" --unit serial --cache target/packages
"$xumi" project "$app" --locked --cache target/packages
"$xumi" project "$app" --locked --emit sv > target/uart.sv
```

用空缓存起步，第二条命令只编译 `queue` 和 `serial`。第三条复用这两个单元，构建 `grant` 和 `@root`，对照 35 拍独立预期。每个单元的 `state` 为 `rebuilt` 或 `reused`，`traces` 按测试名列出引擎和检查数。缓存命中沿用已验结果。去掉 `--cache` 可从头编译和重放。

## 输入、可见性和锁

- 清单沿用[工程格式](stage-14.md)。`source`、`libs`、`timing`、`tests`、`images` 和依赖路径相对声明它们的清单。依赖指定 `path` 和准确的 `version`，包名和版本都须匹配。单元可引用直接依赖导出的顶层；不能因为传递依赖已经参加链接，就直接调用它或别包的私有模块。
- 每个包按自己的 `[libraries]`、`library_roots` 和相对导入解析。链接时合并已确定的键和文件，不合并搜索目录。两个包同键不同源、同一键在多个候选根命中、用另一包的镜像初始化本包存储，都会失败。[示例工程](../experiments/stage86projects/workspace/xumi.toml)的 `measure` 和 `events` 分别用自己的库根。
- 只有根可选 `[target]` 和 `extensions`。前者登记 device、primitive、toolchain 及其传递包；只有被列为 `libs` 的 Xumi 模型参与编译。后者支持路径数组或别名表，还可重复传 `--extension DIR`，命令行目录相对调用方。工程构建读取扩展声明并检查库权限，不执行包任务，也不据此宣称通过器件签核。
- `--inputs` 输出 `status: "not_run"`，只解析输入和导入图。加 `--locked` 要求锁已存在且完全一致。常规构建只要有依赖或已有锁就自动验锁。两种报告中的 `inputs` 和 `lock` 使用相对工程路径，`design` 提供当前机器的绝对编译输入，含分包的 `scopes`。选 `--unit` 只缩小构建和 `design`，仍检查整个工作区的声明和锁。
- 新建工程或确认依赖变更后，执行 `xumi project path/to/xumi.toml --write-lock`。只有全工程构建和测试成功才替换同名 `.lock`。根的日常源码、参数和测试编辑不要求改锁。依赖包文件、逻辑库、镜像、目标和扩展闭包按内容和路径校验；对不符的 `xumi-lock-v1`，`E_LOCK.changed` 指明首个变动字段。先核对变动原因，再决定是否更新锁。

## 测试、缓存和失败恢复

默认按隐式有效沿重放。测试文件每行须给出完整 `expect`，可另给 `before`。含显式时钟电平的工程统一加 `--events`，例如：

```sh
target/release/xumi project examples/storage/xumi.toml --events --locked
target/release/xumi project examples/stage10/xumi.toml --events --emit timing
```

每项测试重新开始仿真。失败返回非零状态，标准错误是含 `code`、`message` 的 JSON；测试失配可查 `unit`、`test`、`diagnostic.event` 和主次源位置。`--emit ir|signature|sv|v|timing` 只改变标准输出，仍执行同样的检查。参数覆盖提示单独发到标准错误。

仅将可信目录交给 `--cache`。键包含程序身份、事件模式、单元名及整个编译输入闭包，覆盖实际选中的库和镜像。非编译用途的扩展文件仍受锁保护。单元缓存损坏报 `E_CACHE`；移走错误指出的条目再运行，其他可复用单元不需要清空。没有 `/proc` 的隔离环境用明确路径（如 `/xumi`）运行，以便读取程序身份。

## 实测

[原生测试](../tests/native_project.rs)把仲裁器的 `prefer_b` 取反，第 9 拍沿后 `source_b` 应为 0、实际为 1。带 `--write-lock` 失败时原锁和四个缓存条目均保留。删除根到 `queue` 的直接依赖后，`serial` 仍能看到它，根的访问报 `E_VISIBILITY`。[目标包测试](../tests/project_targets.rs)还验证搬移、传递文件修改、版本冲突、包环和恢复。

在不含 Python、仓库、旧工具或 `/proc` 的隔离环境，以本地 debug 构建运行[三组验收](../experiments/stage131project/README.md)。采样工程按 6 拍检查阈值、停顿和同时替换。把门限从 32 改为 33，先拒绝旧锁；要求重写锁时，在第 3 拍发现 `ready_in` 应为 0、实际为 1。改动另一项镜像值以及将同内容库换到另一根时，均只重建 `measure` 和根，`events` 可复用。另通过无复位流水的 6 个显式事件和扩展乘法器的 8 拍测试。宿主使用同一程序对照旧工程驱动的原报告字段，采样工程另外逐项比较五种实际产物。
