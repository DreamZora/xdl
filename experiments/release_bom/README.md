# XDL 1.0.0 Linux x86-64 静态交付配套材料

> 以下为历史私有版本的随包说明。当前 Xumi 的静态发行、许可和重链接步骤见[发布指南](../alpha/README.md)。核验旧版时按[当时的附件名与签收记录](VERIFY.md)操作。

本包与同一版本的程序包一起交付，仅供本私有仓库现有成员使用。项目自有部分保留所有权利。第三方材料适用各自原有条款。项目的权利保留不限制第三方条款授予的权利，包括修改、替换库及为调试这些修改而进行的逆向工程。XDL 使用 GNU C Library。其上游版权和许可原文见 `notices/system/`、`notices/common/LGPL-2.1` 及 `glibc/` 源码。

先通过仓库签收记录确认伴随包的 SHA-256。在独立目录解包后，`inventory.json` 列出正式修订、程序 SHA-256、Cargo 依赖、实际链接物与逐文件摘要。`notices/cargo/`、`notices/rust/` 和 `notices/system/` 分别保留锁定依赖、Rust 运行库与发行版的声明。保留构建依赖的声明，不代表每份依赖都直接进入了程序。

## 在相同环境重新链接

使用库存清单中相同的 Linux x86-64、Rust 工具链（包括 compiler_builtins 和随附 LLD）、系统开发库、GCC 与 Python 3。执行以下命令，在当前目录生成新程序。脚本校验清单中的每份文件，使用 `objects/` 中的 ThinLTO 对象和 `args.json` 的真实链接顺序。默认检查结果与发行程序逐字节一致。

```sh
python3 relink.py --output xdl-original
```

## 修改或替换 GNU C Library

`glibc/` 保存 Ubuntu 源码包描述、原始源码、上游签名及本版发行补丁。通过 Ubuntu 的 dpkg-source 解开并应用发行补丁。修改所需代码后，在兼容构建环境中根据 `debian/control` 安装构建依赖，按发行脚本构建。以下命令仅在副本操作，不安装或替换主机库。

```sh
dpkg-source -x glibc/glibc_2.43-2ubuntu2.9.dsc glibc-work
(cd glibc-work && dpkg-buildpackage -b -uc -us)
```

把生成的匹配开发包与运行库包用 `dpkg-deb -x` 解开至单独目录，确认新目录提供所需静态库与启动对象。检查其链接脚本及工具搜索目录，避免绝对路径回到原系统库。也可直接使用准备好的兼容工具链与替换库目录。为替换库显式传入目录，此时不要求输出与原程序相同。

```sh
python3 relink.py --libdir "$replacement_libdir" --output xdl-custom
```

## 从编译器源码构建

`source/` 是该修订的编译输入。项目源码亦在同一私有仓库的对应提交中。第三方 crate 由锁文件指定，来源与校验值见清单。首次构建需能取得依赖或使用相同的已校验缓存。命令生成新的静态程序。路径和环境不同可能改变程序摘要。

```sh
cd source
RUSTFLAGS="-C target-feature=+crt-static --remap-path-prefix=$PWD=. --remap-path-prefix=$HOME/.cargo=/cargo --remap-path-prefix=$HOME/.rustup=/rustup" \
  cargo build --release --locked --bin xdl --target x86_64-unknown-linux-gnu
```
