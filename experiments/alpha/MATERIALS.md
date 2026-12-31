# Xumi · Linux x86-64 配套材料

<!-- XUMI_RELEASE -->

与同一修订的程序包配对使用，分别解包到新目录。核对可信来源的 `SHA256SUMS` 后，从本目录按需执行。

## 从源码离线构建

准备 `inventory.json` 中的 Rust、GCC 和系统开发库。建议用不含空格的构建路径。

```sh
sh source/build.sh
source/target/x86_64-unknown-linux-gnu/release/xumi --version
```

`source/` 是本次默认静态程序的构建输入。锁定依赖的可编辑源码随附在 `source/vendor/`，`.cargo/offline.toml` 明确从这里读取。无需 Git、联网或预热 Cargo 缓存。用 `inventory.json` 的 `compiler` 字段核对产物；工具链、环境或配置变化可能改变结果。编译器使用 ThinLTO，链接输入段数不代表各依赖的代码体积。

## 重新链接，或替换系统库

保留原始解包目录，使用相同工具链、GNU C Library 开发包和 Python 3。首条命令按清单和实际参数顺序重链接，要求输出与发行程序逐字节相同。第二条命令适用于已准备好替代库的情况，输出允许不同。

```sh
python3 relink.py --output xumi-relinked
python3 relink.py --libdir "$replacement_libdir" --output xumi-custom
```

`glibc/` 提供 Ubuntu 发行版源码、签名和补丁。修改时先在副本中解包，按 `debian/control` 准备构建依赖，再构建系统包：

```sh
dpkg-source -x glibc/glibc_2.43-2ubuntu2.9.dsc glibc-work
(cd glibc-work && dpkg-buildpackage -b -uc -us)
```

可用 `dpkg-deb -x` 将开发包及运行库解到独立目录。指定包含静态库和启动对象的目录，检查链接脚本中的绝对路径，避免回到原系统库。无需替换宿主机的库。

Xumi 自有材料采用 NCRL 1.0 Draft 12，见同目录的 `LICENSE`、`LICENSE.zh-CN.md` 与 `RIGHTS.md`。第三方材料另依其原条款。`notices/` 含实际目标的 Cargo 依赖、Rust 运行库与系统声明，GNU C Library 的许可见 `notices/common/LGPL-2.1` 和 `glibc/`。随 Cargo 锁提供的其他平台源码保留原声明，未链接到本次程序。
