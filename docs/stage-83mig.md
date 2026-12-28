# 83　从预览版、第一候选迁移到第二候选

**先保留原程序、项目、库、扩展、镜像和锁，再在副本升级。** 按[迁移验收入口](../experiments/stage83mig/README.md)核对实际程序与包内容。版本字符串相同的开发程序和正式候选可能读取不同的库。用 `release.json` 定位随包源文件，并从独立取得的交付记录核对外包。

## 哪些工程需要修改

| 情况 | 迁移步骤 |
| --- | --- |
| 只切换程序，显式给出的标准库目录仍指向旧包 | 原有的库行为和缺陷会保留。若要取得 F47 修正，需要另行切换标准库来源 |
| 导入 `std.bits` 或旧 `trial.xdl` | 核对 [XMaskMerge](../stdlib/trial/XMaskMerge.xdl) 的来源变化。已加载的库索引即使只实例化其他成员，也会记录这个文件。单独导入 `std.flow` 不引入它 |
| 使用掩码合并 | [F47](stage-78lang.md) 修正了旧值未知、掩码有效时新位丢失的问题。更新值可能已知，变化标志仍可能未知。重新核对依赖初值的断言、综合面积与时序，不从通用门数推测具体器件结果 |
| 多个库根和 `-o` | [F48](stage-78output.md) 会提前拒绝占用备选库目录的输出。将产物改到独立目录。若旧程序已占用目录路径，先确认文件归属再移走 |
| 使用项目编辑器 | [F51](stage-81editor.md) 的修正在 Python 编辑器。更新编辑器源码，用 `--project` 指向单工程清单并重启。保留显式目录或精确映射，不把多包工作区的私有根合并 |
| 从 0.6.0 预览版升级 | 先查[上一轮迁移](stage-76.md)。查看物理绑定后的双 RTL 时使用 `bound_connections`，逻辑坐标仍读 `connections`。旧错误包用对应版本重放，跨版本会收到 `E_BUNDLE` |

### 核对锁和恢复

在副本中先运行以下命令。`project` 是工程清单，`candidate` 是解包后的 xdl 绝对路径，工程工具来自同修订的源码。直接调用裸 xdl 不会自动处理 Python 工程的 `xdl.lock`。

```sh
python3 -m xdl_tools project "$project" --compiler "$candidate" --locked
```

若报告 `E_LOCK`，先检查变更项。例如 [Masked](../experiments/stage78lang/Masked.xdl) 直接导入 std.bits 时，变化应限于 `imports / stdlib/trial/XMaskMerge.xdl / sha256`。来源和行为经确认后，在副本显式更新，再锁定复验。

```sh
python3 -m xdl_tools project "$project" --compiler "$candidate" --write-lock
python3 -m xdl_tools project "$project" --compiler "$candidate" --locked
```

重制锁只记录当前输入。仍需对照独立的输入输出、边沿、首错和综合成本。若要撤回，将程序、工具、工程及依赖与锁一起切回保存的原件，重跑原有检查。保留旧库的工程也会重新见到旧行为。
