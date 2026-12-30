# XDL 本机开发验收包

从解包目录逐步试用。以下调用只使用包内的 XDL 程序、标准库、源码和向量：

```sh
./xdl catalog check --std --library-root stdlib
./xdl examples/std/dispatch.xdl --library-root stdlib --sim examples/std/dispatch.jsonl
./xdl examples/std/dispatch.xdl --library-root stdlib --emit sv > dispatch.sv
./xdl examples/std/quota.xdl --library-root stdlib --sim examples/std/quota.jsonl
./xdl examples/std/transport.xdl --library-root stdlib --events examples/std/transport.jsonl
```

`dispatch` 在两个发起方间仲裁，将带操作码、标签和有符号增量的记录送进单槽、队列和流水，最后交给两个可以分别暂停的接收端。第 7 拍 `apply` 已取走首笔数据，`audit` 仍须保持。修改时用同一份向量重跑，核对每个接收端的实际交付。

`quota` 先合计获准的请求，再累加到饱和计数器。第 3、4 拍的计数都是 63，只有第 4 拍超限。`transport` 把成对的记录送入异步 FIFO，从另一时钟域逐条取回。事件 36 复位取消半组，重启后交付 18、28。使用静态 ORC 包时，可在仿真命令后加 `--engine orc`，检查末行 `engine`。

这是内部本机验证材料，适用 [RIGHTS.md](RIGHTS.md) 的范围，不能作为正式发行包分发。`dependencies.json` 列出对应工作区的 Rust 目标依赖，不包含 LLVM 或外部 EDA。解包目录外的 `report.json` 标明实际执行程序的摘要与验收结果。
