# 验证 xumi vendor 的锁、取回与离线恢复

从仓库根运行：

```sh
cargo test --locked --test vendor_cli
cargo build --release --locked
XUMI_COMPILER=target/release/xumi python3 -m unittest experiments.stage126vendor.test_vendor -v
```

Rust 测试用第 20e 阶段第一个 SHA-1 提交的已知锁和原始文件核对默认离线安装、缺项、重复运行和本地编辑。隔离复测需要 Linux、procfs、可运行无特权命名空间的 Bubblewrap、ldd、Python 3.11+、Git（含 SHA-256、HTTPS 和 http-backend）、OpenSSL 命令与本机回环端口。

[宿主验收器](test_vendor.py)复用[第 20e 阶段的用例](../stage20e/test_git.py)。每次原生调用都清空环境，挂载本次 `xumi`、临时输入与所需动态库。离线安装和普通编译断网且不挂载 Git 或来源。只有显式取回才加入 Git 和 procfs；仅回环 TLS 用例共享网络。服务端和旧入口互认对照运行在宿主，不在原生程序的启动链中。

在 Linux x86-64、Git 2.53.0 上，开发构建通过 20 项隔离用例及 Rust 离线测试。实际请求触发编辑后旧锁和编辑均保留；将旧锁只读挂载使切换失败，原树恢复，解除挂载后成功升级。SHA-256 工程按 A → B → A → 离线 A 重放，每步检查输入 0、1：A 输出 1、0，B 输出 0、1。来源摘要与锁逐文件相符；四种输出在 B 均改变，回退与离线恢复后逐字节回到 A。HTTPS 只测临时回环服务器。

用户命令及失败恢复见[使用说明](../../docs/stage-126-vendor.md)。
