## 从编译器源码构建

`source/` 包含同版 XDL 编译输入和 Cargo 锁。请准备清单列出的 Rust 工具链、系统开发库和已按锁校验的 Cargo 缓存。程序使用静态 PIE、压缩相对重定位、全程序链接优化和单一代码生成单元。下列命令从解开的材料目录运行。构建路径请避免空格。工具环境变化可能改变程序摘要。

```sh
cd source
export CARGO_PROFILE_RELEASE_LTO=fat
export CARGO_PROFILE_RELEASE_OPT_LEVEL=2
export CARGO_PROFILE_RELEASE_CODEGEN_UNITS=1
export CARGO_PROFILE_RELEASE_PANIC=unwind
unset CARGO_ENCODED_RUSTFLAGS
RUSTFLAGS="-C target-feature=+crt-static --remap-path-prefix=$PWD=. --remap-path-prefix=${CARGO_HOME:-$HOME/.cargo}=/cargo --remap-path-prefix=${RUSTUP_HOME:-$HOME/.rustup}=/rustup -C link-arg=-Wl,-z,pack-relative-relocs" \
  cargo build --release --offline --locked --bin xdl --target x86_64-unknown-linux-gnu
```

跨库优化可能把多份 Rust 归档合并进同一对象。清单标记 rustc 最终解析的 Rust 运行库与实际传给链接器的目标文件，不能由此推算每个依赖对程序字节数的贡献。重新链接时沿用已生成的 Rust 对象，替换系统库无需重新执行上述编译。
