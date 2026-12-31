# 20e · 固定 Git 源码库和离线重放

## 验收前约定

将显式获取与[工程清单和编译](logical-project.md)分开。工程只声明本地路径，例如 `[libraries]` 里的 `"common.math" = "vendor/math/math.xum"`。另用同级 `vendor.toml` 声明每份来源的完整提交号、入口和要取的普通 Xumi 文件。不在构建时联网、求解版本、检出仓库或运行库提供的脚本。

- `python3 -m xumi_tools.vendor vendor.toml --cache CACHE --write-lock` 显式读取可信本地 Git 或 HTTPS 来源，生成内容锁及缓存。`--fetch` 按已有锁重新读取。省略动作或传 `--offline` 只按锁核对缓存与安装结果。覆盖完整 40 位、64 位提交号，拒绝分支、短号、标签对象、同源异版和逻辑键冲突。
- 仅在临时目录自建两种对象格式的仓库。固定提交 A 后编辑工作树并提交 B，第一次获取仍须拿到 A。比较 A → B → A 及移走仓库、隐藏 Git 后的离线恢复。另在本机回环接口建立临时 TLS Git 服务，验收显式 HTTPS 和错误证书。禁止直接访问外网。
- 只安装清单中列出的内容，核验逐文件 SHA-256。拒绝目录逃逸、链接、缓存或锁损坏、未声明输出与本地改动。检查失败后原工程、旧锁、原有安装和源仓库未被覆盖。隔离 Git 配置、钩子与过滤器。
- 用 Rust `--library common.math=vendor/math/math.xum` 在临时工程对照逻辑库回放、来源及离线恢复。验收命令为 `XUMI_COMPILER=target/release/xumi python3 -m unittest discover -s experiments/stage20e -t .`。分列工具依赖、未执行项及本地可信边界。

## 使用方法

[获取工具](../xumi_tools/vendor/__main__.py)需要 Python 3.11+。只在首次固定或明确重新获取时需要 Git。以下示例对应[临时测试仓库](../experiments/stage20e/fixture.py)的第一个 SHA-1 提交。实际使用时将仓库位置、完整提交号和文件列表改为自己的来源。

工程目录 `app/` 中的 `xumi.toml` 写本地路径，`Top.xum` 只使用逻辑键。取得库前，该本地目录可以不存在。

```toml
version = 1
top = "Top"
source = "Top.xum"

[libraries]
"common.math" = "vendor/math/math.xum"
```

```xumi
import common.math as Math
module Top(in x: bit, out q: bit) {
    inst unit = Math.Op(x = x)
    drive q = unit.q
}
```

同级 `app/vendor.toml` 给出完整来源。库索引 `math.xum` 导出 `impl/Op.xum` 中的 `Op`。两者都须列入 `files`。每份 `[[source]]` 安装到 `vendor/<name>/`，文件相对于对应 Git 仓库根。可以列出多份来源及多个逻辑键。包与库的可见性、各个索引的完整依赖仍交由编译器与[工程构建](logical-project.md)检查。

```toml
version = 1

[[source]]
name = "math"
git = "../repo"
rev = "fea97bb6a13e38e110d17ba130668581bec3bc0d"
files = ["math.xum", "impl/Op.xum"]
libraries = { "common.math" = "math.xum" }
```

在包含 `app/`、`repo/` 的目录运行以下命令，确保能导入 `xumi_tools`，并让 `XUMI_COMPILER` 指向支持逻辑导入的 Xumi。固定本地提交时可用 `git -C repo rev-parse HEAD` 取得完整编号，再将它写入 `rev`。

```sh
python3 -m xumi_tools.vendor app/vendor.toml --cache cache --write-lock
python3 -m xumi_tools.project app/xumi.toml --compiler "$XUMI_COMPILER" --write-lock
python3 -m xumi_tools.vendor app/vendor.toml --cache cache --offline
python3 -m xumi_tools.project app/xumi.toml --compiler "$XUMI_COMPILER" --locked
"$XUMI_COMPILER" app/Top.xum --library common.math=app/vendor/math/math.xum --emit sources
```

两份锁文件分开维护。提交工程时可一起保留两份清单和两份锁文件。只传锁无法恢复缺失的源码，离线环境还需要预先带上 `cache/` 中的对应内容。

| 入口 | 读取和写入 |
| --- | --- |
| `vendor --write-lock` | 显式取指定提交，核对普通文件与入口映射，按文件内容填充缓存。安装成功后更新 `vendor.lock`。有意换版时先改 `rev` 再运行 |
| `vendor --fetch` | 已有锁时显式重新获取，按原锁逐文件核对，补充缺少的缓存。内容异常的缓存拒绝复用，也不会被静默覆盖 |
| `vendor` 或 `vendor --offline` | 不运行 Git，不访问来源，只用清单、`vendor.lock` 和缓存。缺项即失败。安装树已吻合时不重写，整棵树缺失时可重新生成 |
| `project --write-lock` 或 `project --locked` | 解析本地依赖，生成或复核 `xumi.lock`。常规编译没有获取步骤，换库后须显式更新工程锁。直接编译 `--library` 也不会下载或检查 Git 来源 |

## 来源和失败边界

- 本地路径相对 `vendor.toml` 所在目录，也可以是绝对路径。支持具有普通 `.git/objects` 的本地仓库和裸仓库。[读取器](../xumi_tools/vendor/git.py)使用临时裸仓库读取对象，忽略源工作树。HTTPS 使用显式取回指定提交的浅获取，禁止重定向、交互凭据、继承用户 Git 配置和仓库钩子。默认验证服务器证书，可用 `--ca-file` 指定信任的 CA 文件。仅支持无内嵌凭据的简单 HTTPS 地址，不处理 SSH、HTTP、子模块、LFS 过滤器或脚本。服务器须允许按该提交号抓取。
- 只接受完整小写十六进制提交号。文件列表仅允许相对 `.xum` 路径和 Git 普通非可执行文件，拒绝符号链接、重复与路径越界。清单中的同一来源不能固定两个版本，逻辑键不得重复。缓存按文件 SHA-256 共享字节，安装到不同路径时各自复制。锁另记逻辑键、文件路径、来源、提交号与整体内容摘要。
- 原有 `vendor/` 必须与旧锁完全相符，额外文件、局部删除、空目录、链接和本地改动都会阻止覆盖。先在同一文件系统准备新目录，再切换安装，写锁失败时恢复原目录。安装前还会复查获取期间的更改。请使用可信工程、锁、Git 来源、工具与本地缓存，并保证安装时单写者。内容摘要用于识别误改，未验证作者签名。多路径切换未提供崩溃恢复或并发事务保证。工具不解析所取源码中进一步引用的路径，也没有为编译器提供不可信工程沙箱。

## 复测记录

预登记 `12d1647`，实现 `3ff5088`，[初始回归](../experiments/stage20e/test_git.py) `eb430d1`。随后复现两处漏检。获取期间编辑叶文件后仍会覆盖旧树，`841be63` 在发布前复查。将叶文件摘要改为同一缓存中索引的有效摘要时，单文件核对未能检出，`99bf610` 增加整份锁记录校验。

Linux x86-64，Python 3.14.4、Git 2.53.0、OpenSSL 3.5.5、XDL 0.6.0，候选 SHA-256 为 `de6bf6ba02b08fd19013d68a423c994585e5146b51f27696ce9e9b74b8d7f92a`。从仓库根运行，需可用的 `git http-backend`、OpenSSL 命令与本机回环端口。

```sh
cargo build --locked --release
XUMI_COMPILER=target/release/xumi python3 -m unittest discover -s experiments/stage20e -t . -v
```

18 项通过。所有仓库和证书均在临时目录自建。两种 Git 对象格式都用真实的回环 TLS 服务执行了 GET 和 POST，未信任证书时失败，显式指定本次 CA 后成功。未访问公网或测试实际托管服务。两份不同来源各安装两个同内容文件，只产生两份缓存，安装文件相互独立。

[编译与回放](../experiments/stage20e/test_compile.py)对两种对象格式分别运行 A → B → A → 离线 A。A 对输入 0、1 输出 1、0，B 输出 0、1。合计 16 个解释器样本。每步将 Rust 来源清单与取得文件的摘要配对，四种输出在 B 均改变，回退及离线恢复后逐字节相同。B 配 A 的工程锁时报 `E_LOCK`。移走源仓库与安装树、清空 PATH 后，工程构建独立失败且没有生成安装树，运行离线命令后才恢复。四种输出核对到生成文本，未做外部综合或硬件等价证明。
