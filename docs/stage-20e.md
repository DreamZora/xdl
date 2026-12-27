# 20e · 固定 Git 源码库和离线重放

## 验收前约定

将显式获取与[工程清单和编译](logical-project.md)分开。工程只声明本地路径，例如 `[libraries]` 里的 `"common.math" = "vendor/math/math.xdl"`。另用同级 `vendor.toml` 声明每份来源的完整提交号、入口和要取的普通 XDL 文件。不在构建时联网、求解版本、检出仓库或运行库提供的脚本。

- `python3 -m xdl_tools.vendor vendor.toml --cache CACHE --write-lock` 显式读取可信本地 Git 或 HTTPS 来源，生成内容锁及缓存；`--fetch` 按已有锁重新读取。省略动作或传 `--offline` 只按锁核对缓存与安装结果。覆盖完整 40 位、64 位提交号，拒绝分支、短号、标签对象、同源异版和逻辑键冲突。
- 仅在临时目录自建两种对象格式的仓库。固定提交 A 后编辑工作树并提交 B，第一次获取仍须拿到 A。比较 A → B → A 及移走仓库、隐藏 Git 后的离线恢复。另在本机回环接口建立临时 TLS Git 服务，验收显式 HTTPS 和错误证书。禁止直接访问外网。
- 只安装清单中列出的内容，核验逐文件 SHA-256。拒绝目录逃逸、链接、缓存或锁损坏、未声明输出与本地改动。检查失败后原工程、旧锁、原有安装和源仓库未被覆盖。隔离 Git 配置、钩子与过滤器。
- 用 Rust `--library common.math=vendor/math/math.xdl` 在临时工程对照逻辑库回放、来源及离线恢复。验收命令为 `XDL_COMPILER=target/release/xdl python3 -m unittest discover -s experiments/stage20e -t .`。分列工具依赖、未执行项及本地可信边界。
