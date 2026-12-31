# 55　独立交付与开销核对约定

## 隔离判据

宿主端准备输入、生成独立预期、比较 54 的 Python 锁和启动子进程。每次只在空的 Linux 挂载命名空间里提供一个 `/xumi`、`ldd` 列出的 ELF 运行库和只读工程，用 bubblewrap 清空环境并隔离网络。没有 Python、PATH、工程工具、包缓存或 SDK。验证默认版，另换带 LLVM 21 共享库的 ORC 版。只接受可信的程序与输入。

- [Bank 工程](../../examples/stage54bind/Bank.xum)使用包含组合逻辑和寄存器的本地包，再显式指定另一个仅含物理绑定的包。对照精确文件入口、目录、锁及交换顺序。分别检查两个 RTL 和两级 RTLIL、48 拍沿前与沿后、96 次显式电平、默认版拒绝 ORC、可选版实际启用 ORC，以及显式选择 lab 后的两个物理 RTL。仿真执行普通 Xumi。外部 Verilog 模型不进入解释器。只检查静态物理替换，数字网表回放另测。
- [两层计算](../stage54perf/fixture.py)仅用普通 Xumi 和包数据，显式指定根，私有依赖路径含空格。按 4,096 拍核对每个乘积、复位和延迟。无入口时须拒绝逻辑导入。两种工程均检查修改登记内容后旧锁失效、还原后可复用。

## 配对测量

用同样的 Rust 版本和默认 release 构建 54 末版 `8c1ce0ed` 与候选。体积取未 strip 的 ELF 字节数，不包含动态库。功能验证和计时分开，计时直接启动进程，绑定同一个逻辑核、禁用 PATH 查找，不计隔离启动、准备激励、写文件和校验的时间。未清空页缓存。

1. 无库沿用[54f](../stage54perf/README.md)单文件全积、新 V1 会话首份 SV、同会话修改错误与恢复、首个贡献非零的样本、热回放和进程峰值。保持相同检查强度，比较旧版和新版。
2. 两层计算只用新版。以同一工作目录、同一批文件分别对照逐键绑定与根包入口、根包入口与额外检验已有锁。记录命令行新进程至完整 SV、至第一个非零正确样本及完整 4,096 拍返回。完整交付计时到标准输出 EOF，不含等待进程退出时宿主可能的轮询睡眠。不同入口的附加检查单列。若额外耗时明显，用同进程预热后的重复请求核对来源，区分启动和重复读取成本。

每组预热一对，12 对正式测量，轮换三个组，AB 与 BA 各 6 次。保留所有原始行和核验摘要。复用 54f 的中位数、比值绝对中位差和筛查线，任一时间或内存配对中位比超过 1.15、偏离 1 大于两倍离差且至少 10/12 变慢就复测并定位。性能数字是本机端到端观察。小样本无法说明等速、解释内核加速、面积或器件时序。

## 复测

在仓库根运行。默认程序无需安装 LLVM，下面的第二个程序按 [7d.3](../../docs/stage-7d3.md) 配置 LLVM 21。需要 Python 3.11+、Linux、Git、tar、bubblewrap 可创建用户和网络命名空间、ldd、strace。仅运行可信二进制。新旧版使用各自的 Cargo.lock。

```sh
set -eu
work=$(mktemp -d)
mkdir "$work/old"
git archive 8c1ce0ed Cargo.toml Cargo.lock build.rs src \
    examples/orc_edits.rs examples/orc_replay.rs examples/engine_reuse.rs |
    tar -xf - -C "$work/old"
(cd "$work/old" && cargo build --locked --release --bin xumi)
cargo build --locked --release --bin xumi --target-dir "$work/default"
cargo build --locked --release --features llvm-orc --bin xumi --target-dir "$work/orc"
exe="$work/default/release/xumi"
python3 -m experiments.stage55install --compiler "$exe" --orc "$work/orc/release/xumi" \
    --out "$work/results.json"
python3 -m experiments.stage55install.audit --compiler "$exe" > "$work/audit.json"
for trial in main recheck; do
    python3 -m experiments.stage55install.measure --old "$work/old/target/release/xumi" \
        --compiler "$exe" --cpu 8 --out "$work/$trial.json"
done
python3 -m unittest discover -s experiments/stage55install -t .
```

按本机可用逻辑核设置 `--cpu`。最后一行离线核验仓库中的归档。每组计时可用 `--rounds 2` 冒烟，不用于判定。文件访问探针独立执行，分别运行只发一次和连续发两次相同请求的进程，按系统调用次数相减统计新增一次热请求的操作。两种路径的编译结果、首请求和复用定义均受检。性能测试不启动探针或 bubblewrap。
