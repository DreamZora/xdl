# 31b · 把存储镜像纳入工程输入

[三字 ROM](../examples/storage/rom.xum) 用 `init CODE` 指定初值。把 [xumi.toml](../examples/storage/xumi.toml)、[xumi.lock](../examples/storage/xumi.lock)、源码、镜像和事件文件一起复制，就能离线构建。只用 Rust 时仍可直接传 [`--image`](storage.md#rust-存储与镜像)。

```toml
version = 1
top = "Rom"
source = "rom.xum"

[images]
CODE = "rom.hex"

[tests]
read = "rom.jsonl"
```

在仓库根构建默认编译器后运行。第一条校验已提交的锁并读完五个事件。第二条还需 Yosys，依次综合四种输出。

```sh
python3 -m xumi_tools project examples/storage/xumi.toml --compiler target/release/xumi --events --locked
python3 -m xumi_tools resources examples/storage/xumi.toml --compiler target/release/xumi --events --synth all
XUMI_COMPILER=target/release/xumi python3 -m unittest discover -s experiments/stage31b -t .
```

在本次环境中，读出值依次为 10、165、255、0、165。地址 3 越界读零。SystemVerilog、Verilog、RTLIL、门级输出在通用综合下分别为 7、7、7、3 个组合单元，均无触发器。这里只检查这个异步读的小表。

## 修改镜像和跨包使用

- 键为区分大小写的 ASCII 标识符。值为相对**声明它的清单**的文件路径。沿用编译器的逐字十六进制格式，不限制文件扩展名。存储声明决定字宽和深度，数据错误能回到镜像和声明两处。
- 在用到镜像的最底层包声明。上层能使用依赖带来的绑定。子包不能借用父级或兄弟包的输入。多个包可共享同名同一文件。镜像路径各级使用普通目录和文件，避免搬移时丢失链接目标。拒绝符号链接、同名异源、同文件异名、硬链接别名和与其他输入重叠。构建和直接读取 IR 的工具都检查包边界。
- 根与依赖包分别锁住声明的路径和原始字节 SHA-256。即使改动不影响字值，旧锁也会失效。确认新输入后把第一条命令的 `--locked` 换为 `--write-lock`，检查锁差异再提交。坏字、错预期等失败不发布新锁和缓存。无镜像工程保留原格式。
- [编辑器](stage-31-editor.md)可诊断未保存的数据。资源与时序工具从工程读绑定并核对报告来源。资源命令的 `--events` 用于工程里的显式事件，不能给工程另传 `--image` 覆盖清单。

[事件查询](stage-32.md#工程镜像与故障回放)使用同一份绑定，报告可从读端口追到初值声明。清单、依赖锁和工具报告保留所有已声明的镜像，网表只列展开后实际使用的镜像。例如声明 DATA 和 SPARE、只用 DATA 时，修改 SPARE 仍需重锁和更新报告，生成硬件不变。资源与时序工具按 IR 逐项检查网表中的实际使用集合、名称和摘要，多报、漏报、错报均拒绝。

## 验收与边界

[14 项回归](../experiments/stage31b/test_images.py)包括复制前后的身份、恢复缓存、旧报告和一次边界绕过。直接链接时，顶层提供 CODE 足以让底层 Rom 编译成功。若叶包遗漏声明，工程入口和面向 IR 的检查都必须在叶包报 `E_IMAGE`。[四套 R8 工程](stage-31-r8.md)在 machine 包同时绑定 CODE 和 DATA，按相同的锁搬移后重放 63,362 个事件。

给[时序示例](../experiments/stage15/Ram.xum)的两字 RAM 加上 `init DATA` 后，约束导出记录路径和摘要，状态为 `not_run`。换字后校验旧报告得到 `E_STALE_REPORT`。用 SG13 库实际请求映射时，当前时序适配器只接受无镜像 RAM，明确返回 `E_UNSUPPORTED`。在目标有可核对的初始化电路或存储模型前，不能据此承诺上电内容或时序达标。
