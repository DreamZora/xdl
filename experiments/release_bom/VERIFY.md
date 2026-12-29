# 1.0.1 静态交付的配套材料

工程包和配套包必须来自同一次发行。使用可信的仓库副本，在根目录执行下列命令。设 `dist` 为已下载两个归档的目录。第一次检查仅需 Python 3.11+ 标准库，按[独立签收记录](receipt-1.0.1.json)复核两个归档、清单、各文件摘要、版本、源码修订、程序、锁文件、默认特性、依赖、工具链和链接对象。它不执行归档内的任何代码。

```sh
kit="$dist/xdl-1.0.1-linux-x86_64.tar.gz"
materials="$dist/xdl-1.0.1-linux-x86_64-materials.tar.gz"
python3 -m experiments.release_bom.review --version 1.0.1 "$kit" "$materials"
```

## 重新链接

下列验证会执行经上述核对的重链接脚本及新生成的程序。准备发行时的 Linux x86-64 系统开发包、Rust 工具链、GCC 和 LLD。重链接无需 Cargo 缓存或联网。

```sh
python3 -m experiments.release_bom.replay --version 1.0.1 \
  --libdir /usr/lib/x86_64-linux-gnu "$kit" "$materials"
```

在临时目录按默认路径链接一次，再把同版 GNU C Library 的五个实际输入复制到另一目录，显式重定向后链接一次。原系统的数学库查找脚本引用绝对路径，复测时把实际贡献输入段的 `libm-2.43.a` 复制为 `libm.a`。根据 LLD 链接图逐项核对五个副本的实际路径和输入段数。两份程序都须与归档中的 `xdl` 逐字节一致，并各自通过随包 Blink 的五次采样。最后篡改临时副本中的 Rust 对象，确认脚本在链接前拒绝且没有输出。这里只验证同版库重定向，替换为不同实现后需另验兼容性。

## 从指定源码重建材料

将 `kit_dir` 指向已解开的工程包，`sources` 指向配套包内的 `glibc/`，`out` 指向不存在的新目录。另需完整 Git 历史、已按锁文件校验的离线 Cargo 缓存、Rust 文档及[声明收集环境](../../docs/stage-84bom.md)。不要在目标主机上安装或替换系统库。

```sh
revision=$(python3 -c 'import json; print(json.load(open("experiments/release_bom/receipt-1.0.1.json"))["revision"])')
python3 -m experiments.release_bom --version 1.0.1 --revision "$revision" \
  --compiler "$kit_dir/xdl" --glibc "$sources" --out "$out"
cmp "$materials" "$out/xdl-1.0.1-linux-x86_64-materials.tar.gz"
```

1.0.1 使用 Fat LTO、O2、单代码生成单元、unwind、静态 PIE 与 RELR。Rust 归档可以合并进一个目标文件，不能依据文件名反推各依赖的体积。收集时读取最终一次 rustc 的已解析库列表，只保留目标工具链运行库的名称和摘要。系统输入来自链接图。构建日志和本机工作路径不随包发行。随包源码构建命令见[本版说明](SOURCE-1.0.1.md)。

[1.0.0 的签收记录](receipt.json)单独保留。复查旧版只需对旧版的一对归档使用 `--version 1.0.0`，旧版的[重建命令](../../docs/1.0-materials.md)仍然有效。
