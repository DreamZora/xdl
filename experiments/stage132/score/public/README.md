# 独立读写时钟：公开最小例和跨领域对照

从仓库根运行。主机测试需要 Python 3.10+、Icarus（含 `vvp`）和 Yosys。工程本身只用 `xumi`。

```sh
cargo build --release --locked
xumi=target/release/xumi
"$xumi" memory experiments/stage132/score/public/separate.xum
python3 -m experiments.stage132.score.public "$xumi"
cargo test --locked --test storage_ports rejected_coincident_edges_retry_atomically_with_a_zero_mask
```

[一行二位表](separate.xum)从冷启动开始，用 22 个事件检查两端停钟、同沿读写、
单侧复位、禁写、禁读、零掩码和只写高位后读出 `1x`。读复位清输出，表仍保留；
写复位禁止写，另一端仍然可以读。每个工程均把跨域读改为 `read_old` 和 `read_new`，
要求错误落在存储操作数上，再注入同一行非零写，核对报错前输出的完整前缀。
命令行重新运行和原沿重试不同；[Rust 事务检查](../../../../tests/storage_ports.rs)
在原解释器实例同样的时钟电平把掩码清零后再试，检查子表与父模块均未提前推进。

- [采集](../../dual_capture.xum)按字节写，读口一次取一对。用[独立字节字典](../../device/oracle.py)
  和[手写 SV](dual_capture.sv)对照；反转半字选择应在事件 1028 将 `0xedb8` 误读为 `0xb8ed`。
- [系数](../../coefficients.xum)按对写，滤波端在下降沿取一项。
  用[独立分量数组](../../__main__.py)和[手写 SV](coefficients.sv)对照；
  停读仍改变分量选择应在事件 242 将 5 位编码 `00011` 误读为 `10101`。

预期直接与解释器、手写 SV 和四种 Xumi 输出综合前后比对。故障改动同时施加到
手写 SV 和 Xumi，逐路比较首差、受影响的事件数和位数。JSON 中的 `costs` 是
Yosys `synth -flatten -noabc` 的通用门数、最长组合级数与触发器位数。
