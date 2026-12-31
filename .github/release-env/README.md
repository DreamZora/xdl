# Linux x86-64 发布环境

在 Ubuntu 26.04、Docker Engine、Git 完整历史和非 root 账户下，从仓库根运行。宿主需要 Python 3.11+、curl、系统 CA 证书及带运行库声明的 Rust 工具链。只对已审阅的提交执行。

```sh
export RUSTUP_TOOLCHAIN=1.99.0
rustup toolchain install "$RUSTUP_TOOLCHAIN" --profile minimal --component rust-docs
work=$(mktemp -d)
.github/release-env/build.sh "$(git rev-parse HEAD)" "$work/release"
ls "$work/release/assets"
```

脚本只接受当前提交的完整 ID 和新目录。[打包器](../../experiments/alpha/README.md)从干净检出并行构建两套静态程序、配套材料和 Xmake 插件，比对归档字节，复查链接材料，隔离运行示例并回放硬件。成功后 `assets/` 中有三个归档、`verification.json` 和 `SHA256SUMS`。此命令不打标签、不发布。用 `.github/tests/xmake.sh "$work/release/kit/xumi" "$work/release/assets/xumi-xmake-addon.tar.gz"` 在[独立沙箱](../tests/README.md#验证-xmake-插件归档)中联验插件与静态程序。

- **联网准备**：按 `Cargo.lock` 将依赖下载到一次性缓存。[Dockerfile](Dockerfile) 固定 Ubuntu 26.04 根镜像，APT 用 Ubuntu 签名密钥核对 [2026-12-27 的软件仓库快照](https://snapshot.ubuntu.com/)。同一快照提供 glibc 开发包和四份对应源码；版本与源码摘要以[物料清单](../../experiments/release_bom/__init__.py)为准。
- **断网构建**：容器只读挂载源码、Rust 工具链和 glibc 源码，只有临时目录和一次性 Cargo 缓存可写。运行器不向容器传入令牌、宿主用户目录或 Docker 套接字。
- **隔离检查**：`strace` 跟踪 `bwrap --unshare-all` 启动的程序。Docker 默认 seccomp 阻止建立命名空间，默认 AppArmor 策略阻止内部挂载，因此仅此容器解除这两项外层过滤。进程仍使用普通用户，丢弃全部外层能力并禁止提权。宿主必须允许 `/usr/bin/bwrap` 创建用户命名空间；缺少该能力应终止构建。

更新 glibc 时，同步检查根镜像、[快照日期](build.sh)、开发包与源码清单，重新跑完两次构建和解包验收。不要通过修改宿主的系统库或省掉隔离测试来消除差异。
