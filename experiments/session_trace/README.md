# F24 · V1 轨迹缓冲对照

基线为 `f3d6050` 的默认与 ORC 发布构建。维持 V1 的每行一个完整对象，默认选项及字段次序继续逐字节相同。新增的 `"stream_trace":true` 仅用于有 sim 或 events 的请求，允许先发送 trace 数组，其他字段在结果确定后写出。对照解码后的每个字段与逐行 CLI 轨迹。输入仍按一次完整快照读取。单个响应未换行前不可当作成功，也不能在一条请求中继续送入新激励。

先检查空文件、首错、跨 64 KiB 后的错误、连续请求恢复、显式事件未知位、可选 ORC 与离线捕获。失败保留已完成观察的原始 JSONL 摘要。基准用 Fifo2 一次相同长轨迹，交错至少七对，按进程峰值 RSS 和墙钟分别比较。必须实际读取并比较全量输出。改变字段顺序不计作减小输出字节数。若默认路径回退，保持旧版。试用入口单列已有整份激励、产物和捕获包造成的内存占用。

## 复测

Linux、GNU time、Python 3.10+、Rust。将 `base` 指向 `f3d6050` 的默认 release，`basejit` 指向同一版本启用 `llvm-orc` 的 release。两版均使用同一套工具链，分别在仓库根指定可执行文件。

```sh
cargo build --locked --release
cargo test --locked --test stream_trace
python3 -m unittest experiments.session_trace.test_trace
python3 -m experiments.session_trace --compiler target/release/xumi --baseline "$base" --json target/stream.json
CARGO_TARGET_DIR=target/jit LLVM_CONFIG=llvm-config-21 cargo build --release --locked --features llvm-orc
python3 -m experiments.session_trace --orc --compiler target/jit/release/xumi --baseline "$basejit" --json target/stream-orc.json
```

后两条另需 LLVM 21 开发包。每次试验交错七对新进程，包含启动、打开快照、编译、仿真和写文件。计时结束后，父进程读回全部内容并逐字节对照。详见[实测记录](../../docs/stage-16-session.md)。
