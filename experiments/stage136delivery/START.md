# Xumi 本机开发验收包

初次写电路时，运行 `./xumi explain` 选择一个可运行的例子。下面从程序取出一个选位器，直接选择输入的第 2 位（从 0 起）。输入 4 时输出为 1，最后一行应为 `checked: 1`。

```sh
w=$(mktemp -d)
./xumi explain parameters > "$w/pick.xum"
echo '{"inputs":{"d":4},"expect":{"q":1}}' | ./xumi "$w/pick.xum" -P HIGH=false -P INDEX=2 --sim -
```

## 从包内标准库运行工程

从解包目录执行：

```sh
./xumi catalog check --std --library-root stdlib
./xumi examples/std/dispatch.xum --library-root stdlib --sim examples/std/dispatch.jsonl
./xumi examples/std/dispatch.xum --library-root stdlib --emit sv > dispatch.sv
./xumi examples/std/quota.xum --library-root stdlib --sim examples/std/quota.jsonl
./xumi examples/std/transport.xum --library-root stdlib --events examples/std/transport.jsonl
```

`dispatch` 在两个发起方间仲裁，将带操作码、标签和有符号增量的记录送进单槽、队列和流水，最后交给两个可以分别暂停的接收端。第 7 拍 `apply` 已取走首笔数据，`audit` 仍须保持。修改时用同一份向量重跑，核对每个接收端的实际交付。

`quota` 先合计获准的请求，再累加到饱和计数器。第 3、4 拍的计数都是 63，只有第 4 拍超限。`transport` 把成对的记录送入异步 FIFO，从另一时钟域逐条取回。事件 36 复位取消半组，重启后交付 18、28。使用静态 ORC 包时，可在仿真命令后加 `--engine orc`，检查末行 `engine`。

## 测试停顿和乱序

```sh
./xumi examples/std/retirement.xum --library-root stdlib --sim examples/std/retirement.jsonl
./xumi examples/std/packetizer.xum --library-root stdlib --sim examples/std/packetizer.jsonl
./xumi examples/std/inspection.xum --library-root stdlib --sim examples/std/inspection.jsonl
./xumi examples/std/group_mux.xum --library-root stdlib --sim examples/std/group_mux.jsonl
```

- `retirement` 先收到标签 1 的响应，但要等标签 0 交付后才能交付它。观察第 8 拍沿前的 `available=0` 和 `can_issue=1`：交付一个旧结果的同一沿可以复用标签 0。
- `packetizer` 从三个字节选取有效项，每两个字节成组。第 16 拍沿前 `dst_keep=0`、`dst_valid=dst_last=1`，这个空尾也要交付。
- `inspection` 接受三路报告，按检查点重排。第 5 拍被阻塞，第 6 拍交付 17827 并开始收集下一组。
- `group_mux` 按整组轮转。第 4 拍第 1 路没有新数据，`grant=0`，不准其他路插入。第 6 拍沿前第 1 路交付尾字节 178，第 7 拍第 0 路才交付 10。

## 用 512 位命令定位一次高位错误

把 `delta` 加宽到 507 位，加上 2 位操作码和 3 位标签，每条命令就是 512 位。以下两次重放的输入完全相同：

```sh
./xumi examples/std/dispatch.xum --library-root stdlib -P W=507 --sim examples/std/dispatch512.jsonl
./xumi examples/std/dispatch.xum --library-root stdlib -P W=507 --sim examples/std/dispatch512_fault.jsonl
```

第一条应通过 9 拍。第二条故意改错第 7 拍沿后 `audit_data` 的最高位：实际为 1，预期为 0。程序输出前 6 拍后报 `E_MISMATCH` 并返回非零状态。换回第一份向量即可恢复。

这是本机验收包。Xumi 自有部分采用 NCRL 1.0 Draft 12，正文见包内 `LICENSE`，中文参考译本见 `LICENSE.zh-CN.md`，适用范围见 `RIGHTS.md`。再分发须遵守第 4～6 条；修改版投入生产性使用前须核对第 22 条。无担保与责任条款见第 15～17 条。

`dependencies.json` 列出对应工作区的 Rust 目标依赖，不包含 LLVM 或外部 EDA，不能代替对应源码和第三方声明。解包目录外的 `report.json` 标明实际执行程序的摘要与验收结果。
