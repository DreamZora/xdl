# Xumi · Linux x86-64

<!-- XUMI_RELEASE -->

本目录含静态程序、标准库和示例。执行以下命令无需安装 Python、LLVM 或 EDA 工具。

```sh
./xumi --version
./xumi examples/blink/Blink.xum --emit sv > Blink.sv
./xumi examples/blink/Blink.xum -P CLK_HZ=12 --sim examples/blink/short.jsonl
```

`Blink` 默认用 50 MHz 时钟驱动 2 Hz 闪烁。仿真把时钟频率参数改成 12 Hz，每 3 拍翻转一次，5 次采样读出 `0 0 0 1 0`。只改成 13 Hz 会因半周期不是整数而在编译期报错。另一个示例 `next.xum` 默认闪烁频率为 1 Hz。

## 运行标准库工程

```sh
./xumi catalog check --std --library-root stdlib
./xumi examples/std/group_mux.xum --library-root stdlib --sim examples/std/group_mux.jsonl
./xumi examples/std/dispatch.xum --library-root stdlib --sim examples/std/dispatch.jsonl
./xumi examples/std/transport.xum --library-root stdlib --events examples/std/transport.jsonl
```

- `group_mux` 用 12 拍核对分组仲裁。第 4 拍组内空闲不能换源，第 6 拍接收尾项后才能轮转。
- `dispatch` 仲裁、缓冲并广播两路命令。把输入换为 `dispatch512.jsonl` 并加 `-P W=507`，可检查 512 位载荷。再换成 `dispatch512_fault.jsonl`，第 7 拍沿后应报告 `audit_data` 的最高位不符。换回正确文件即恢复。
- `transport` 打包采样，经异步队列换钟再逐项交付。事件 36 的复位会取消半组。
- 输出格式另有 `--emit v`、`--emit rtlil` 和 `--emit gates`。逻辑门图仍需针对目标器件映射。其他库和器件扩展须显式指定目录。此包使用解释器，不含 ORC、厂商模型或试用组件。

用 `./xumi --version` 核对程序版本。发布通道、完整源码修订和默认特性见 `release.json`。升级或回退请一起切换程序、库根、调用方和锁，勿覆盖旧目录。

Xumi 自有材料采用 NCRL 1.0 Draft 12，适用范围见 `RIGHTS.md`，英文正文见 `LICENSE`，中文参考译本见 `LICENSE.zh-CN.md`。再分发、无担保与修改版生产性使用分别见第 4～6、15～17 和 22 条。同一发布页中以 `-materials.tar.gz` 结尾的配套材料包 提供对应源码、第三方声明与重链接材料。Xumi 使用 GNU C Library，第三方条款保留原效力，包括修改、替换库及为调试这些修改而进行的逆向工程。
