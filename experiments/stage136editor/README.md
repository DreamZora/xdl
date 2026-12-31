# 无 Python 的编辑工作流

从仓库根运行。构建需 Rust 工具链，隔离复测另需 Linux 用户命名空间、Bubblewrap、Bash、jq、ldd 与常用 Unix 文本工具。

```sh
cargo build --release --locked --bin xumi
cargo test --locked --test editor_format --test editor_navigation --test editor_session --test diff_cli --test diff_paths
bash experiments/stage136editor/recheck.sh target/release/xumi
```

[隔离复测](recheck.sh)在宿主上扮演 LSP 客户端，只挂载指定的可信 `xumi`、动态运行库和[读数工程](../stage124/ports/)的私有副本。隔离进程无网络、无宿主环境变量、无仓库。检查预览、检查退出码、错误写回保护、修复、未保存的双实例插拍、陈旧版本、错误恢复、撤销、定位与改名预览。最后分别在私有副本运行原版和插拍版，独立指定三次沿后输出。

[格式化](../../tests/editor_format.rs)另查链接与权限、时序文件、未展开模块、排版前后回放。[导航](../../tests/editor_navigation.rs)覆盖同名库、跨文件预览、类型形参、数组、常量表及生成接线。[会话](../../tests/editor_session.rs)覆盖 UTF-16、错误帧、未保存的镜像和约束、关闭与重开、过期改名和未打开依赖的磁盘修复。协议和操作见[原生编辑器指南](../../docs/stage-136-editor.md)。
