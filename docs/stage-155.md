# 第 155 阶段：换库时把依赖锁和调用方一起切换

[两个同为 1.0.1 的程序](stage-103-delivery-upgrade.md)对标准库调用名的要求不同。集成工具应先问程序支持哪些接口，再按工程锁和原始测试决定能否换版。在仓库根用当前程序试一次：

```sh
x=target/release/xumi
d=experiments/stage155
"$x" compat describe
"$x" compat check "$d/project.toml" --project experiments/stage14/xumi.toml
```

第二条命令返回 `status: "compatible"`，`selected` 中四个接口均为 1，`project.traces.first.checked` 为 35。新命令是可选的，原有 `project`、`--session-v1` 和 `extensions` 调用不需要先协商。旧程序没有 `compat` 时，用对应发行版的已知合同，不要从相同程序版本号猜测支持范围。

## 确认双方都支持什么

`describe` 报告当前编译的 `engines`、V1 诊断字段和各接口的 `supported` 版本。外部构建器写一份独立[需求表](../experiments/stage155/project.toml)，每项列出它能读取的正整数版本，只写实际消费的接口：

```toml
project = [1]
project_lock = [1]
session = [1]
diagnostic = [1]
```

| 键 | 当前合同 |
| --- | --- |
| `project`、`project_lock`、`matrix` | [清单与依赖锁](stage-131-project.md)分别为 `version = 1`、`xumi-lock-v1`，命名配置结果为 `xumi-matrix-v1` |
| `session`、`diagnostic` | `--session-v1` 的请求和回复版本 1，以及其中的 `diagnostic` 对象。位置、实例或事件允许为空，先判断 `ok` 与 `code` |
| `extension`、`extension_lock` | [扩展清单和锁](stage-133-packages.md)版本 1、2。含任一新版包即用 v2 锁 |
| `task`、`task_report` | 只有 schema 2 的声明式任务可执行；报告是 `xumi-task-v1`。旧脚本只能验锁 |

`compat check FILE` 不带工程时只比较能力。程序在 `selected` 返回共同支持的最高版本；请求中没有可用版本时返回 `E_COMPAT` 和接口名。例如 `session = [8, 1]` 选 1，`session = [8]` 拒绝。未知键或空列表报 `E_REQUEST`。成功输出 JSON 到标准输出，失败退出 1，标准错误为含 `code`、`message` 的 JSON。

- 加 `--project MANIFEST` 会验锁、冷构建默认及全部命名配置、重放已声明测试。显式电平输入加 `--events`。无测试时不从构建成功推断行为正确。各配置共享文件的内容必须一致。
- 扩展检查重复传 `--extension DIR`；可另传 `--extension-lock FILE` 和 `--task PACKAGE:TASK`，见[完整示例](../experiments/stage155/README.md#单独检查扩展任务)。`observed` 列出实际读到的接口版本，混用两种清单时调用方须接受两者，`selected.extension` 只列最高的已用版本。检查结果不改写输入版本。
- `resolved_tasks` 是规范任务名。查看 `task_interfaces` 下的 `references`、默认值和产物，核对 `extension_lock_checked` 后再决定是否授权。协商不启动任务。任务必须从显式指定的根解析；实际运行仍需 [`extensions --run ... --trust`](stage-133-packages.md)。

## 离线安装与回退

构建器或包管理器提供两套完整的本地工程根。各自准备好清单、调用方、源码库、扩展及激励；不兼容的模块名必须在新版工程中显式修改。审阅依赖变更后，分别用 `xumi project MANIFEST --write-lock` 生成工程锁。以下直接使用两套现有锁，`site` 必须是新目录：

```sh
"$x" compat migrate "$old" "$new" xumi.toml --out "$site"
"$x" project "$site/active/xumi.toml" --locked
"$x" compat rollback "$site"
"$x" project "$site/active/xumi.toml" --locked
```

- 第三个参数是两个根内相同的相对清单路径，例如 `app/xumi.toml`。所有依赖都要位于各自显式根内。用普通文件和目录；工作区中的外部目录、缓存和包管理器脚本不会自动带入。显式事件工程在迁移时也加 `--events`。
- [迁移器](../src/commands/compat/migrate.rs)只复制输入清单中的文件和工程锁，保留全部命名配置专用的来源及测试。逐一在副本冷构建，核对原输入、依赖锁和各单元产物。每个原配置必须有至少一条带预期的测试记录；要求新版保留这些测试名、原始激励字节及逐拍结果，可增加测试。
- 同时对照所选特化的顶层名、参数、约束、声明顺序、端口布局、符号、时钟及复位。允许源码与行号移动。已声明的公开任务需保留入口、参数与调用约定；更换工具或配方后仍要重新审阅和实际运行。兼容判断限于这些接口和已检查的样本，不等同于形式证明。
- 全部检查通过后一次发布 `active/`（新）、`standby/`（旧）和 `migration.json`。输出树用作可信、只读的部署目录，切换期间停下其他写入者。Linux 回退要求文件系统支持原子交换目录。回退重新验锁、构建及测试备用版本，并对照迁移时保存的输入。备用版漂移则拒绝；当前版即使损坏也能切回，原当前目录完整保留在 `standby/`。不会删除或改写两个源工程。
- 只读验锁不修补旧锁或缓存。遇到 `E_LOCK` 先看 `changed`，核对库根与实际内容。遇到 `E_CACHE` 将错误指出的损坏条目移开，再用旧命令重新构建。迁移和回退都独立于用户缓存。

## 验收结果

[外部客户端与隔离复测](../experiments/stage155/README.md)使用 `8ac544b8` 的 Linux x86-64 调试程序。环境不挂载仓库、Python 和用户缓存；只有宿主负责准备旧库和核对结果。

- `v1.0.1` 的 `LimitStage` 和当前小写组件调用方均通过十拍。混用根时 V1 在第 11 行定位 `E_VISIBILITY`；同一进程可在错版本和错根之后恢复。第 2 拍将期望饱和值 127 改为 126，迁移返回 `E_MISMATCH`，没有发布目录。换回正确输入，移动安装并移走两套源目录后仍能构建、复用缓存和撤销。过期锁和损坏缓存分别报 `E_LOCK`、`E_CACHE`。
- 保留 [153 的共享计数工程](../experiments/stage153/control/README.md)的默认、非规则、压力和外部模型四组配置。只在 `external` 对应的模型中改错读数，协商指出该配置失配。修复并迁移后，在新目录和回退后均核对 94、99、285、94 拍，未声明的外部 Verilog 不随模型自动打包。
- 旧包在请求脚本时返回 `E_LEGACY`。新包的向量被改动时先报 `E_LOCK`；恢复后显式授权 `lab.mask:check`，回放与预期逐字节相同。[Rust 回归](../tests/compat.rs)另验证同宽引脚换序、任务输入改名、备用目录被改动和新目录损坏时的恢复。
