# 用 xumi vendor 固定源码库

拿到工程、`vendor.lock` 和内容缓存后，直接离线恢复：

```sh
xumi vendor app/vendor.toml --cache cache
xumi app/Top.xum --library common.math=app/vendor/math/math.xum --emit sources
```

这两条命令沿用[第 20e 阶段的两份清单与示例工程](stage-20e.md#使用方法)。第一条只核对并安装，第二条只读取本地文件。普通编译不会查缓存、补文件或调用 Git。缓存路径相对当前目录；`vendor.toml` 中的本地 Git 路径相对清单所在目录。

## 首次固定、补缓存和升级

检查来源并确认信任后，才使用以下两个动作。它们从 `PATH` 选取 Git，在 Linux 上通过同一 `xumi` 的进程监督器执行，需要 procfs 和可写临时目录。每次 Git 调用限时 90 秒。

```sh
# 按清单中的完整提交号首次固定；有意升级或回退时先改 rev。
xumi vendor app/vendor.toml --cache cache --write-lock

# 按当前锁重新取回缺少的内容，不改锁。
xumi vendor app/vendor.toml --cache cache --fetch
```

- `version = 1`，每份 `[[source]]` 必须给出 `name`、`git`、`rev`、`files`、`libraries`。同一个 Git 来源只能固定一个版本。提交号用完整小写十六进制，SHA-1 为 40 位，SHA-256 为 64 位。不能使用分支、短号或标签对象。
- 只取列出的普通非可执行 `.xum` 文件。索引也要列入 `files`。每个库键在同级 `xumi.toml` 的 `[libraries]` 中须指向 `vendor/<name>/<索引路径>`。索引中的依赖是否完整由编译器检查。
- 本地普通仓库和裸仓库只提供对象目录，工作树改动不参与安装。HTTPS 只接受不带凭据、查询或片段的简单地址。服务器须支持按提交号抓取。默认验证证书，可加 `--ca-file FILE`。Git 在新的裸仓库中工作，不继承用户配置、不跟随重定向、不检出或执行仓库钩子。
- 与[旧入口](../xumi_tools/vendor/__main__.py)共用 `xumi-vendor-v1` 锁和按文件 SHA-256 命名的缓存。工程锁 `xumi.lock` 单独维护，换版后须重新核对。内容摘要用于识别改动，不证明来源可信。

省略动作等于 `--offline`，不需要 Git 或源仓库。成功时 stdout 返回 `xumi-vendor-result-v1` JSON，含动作、库映射、文件数及整份锁的 `lock_sha256`。`installed` 只表示是否更换了安装树。即使安装树已一致，仍会核对缓存。

## 失败后怎么恢复

失败返回 1，stderr 的 JSON 给出 `code` 和 `message`。

| 诊断 | 下一步 |
| --- | --- |
| `E_VENDOR_LOCK` | 核对清单与锁是否同版；先恢复损坏的锁。有意换版才用 `--write-lock`。 |
| `E_VENDOR_CACHE` | 缺项可从可信缓存恢复或显式 `--fetch`；内容损坏时先移走出错条目，取回不会覆盖它。 |
| `E_VENDOR_DIRTY` | 保留本地编辑，检查多余文件、空目录、局部删除和链接。需重装时把整棵 `vendor/` 移到别处，再离线恢复。 |
| `E_VENDOR_CHANGED` | 安装期间发生改动。先核对改动，确保只有一个写者再重试。 |
| `E_VENDOR_GIT` | 检查 Git 路径、提交是否可取、证书及工具诊断。取回失败不会转用另一来源。 |

安装在工程同一文件系统内暂存；切换前重查清单、旧锁和旧树。写锁失败时恢复旧树，已核对的缓存条目可保留。这套流程要求可信本地文件和单写者，不提供跨路径的断电事务。

[隔离复测](../experiments/stage126vendor/README.md)覆盖两种 Git 对象格式、旧锁互认、实际回环 HTTPS、获取时编辑、写锁失败回滚和离线恢复后的电路输出。
