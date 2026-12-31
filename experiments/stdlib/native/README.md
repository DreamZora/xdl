# 用静态生成替换计数树

从仓库根运行。只改变工程的逻辑绑定，即可用同一个调用者比较两份实现。

```sh
target/release/xumi examples/native/CountTop.xum --library std.coding=experiments/stdlib/native/coding.xum --sim examples/native/count.jsonl
target/release/xumi examples/native/CountTop.xum --library std.coding=experiments/stdlib/std/coding.xum --sim examples/native/count.jsonl
```

本目录保留 [std.coding](../std/coding.xum) 的全部导出。只有 [XPopCount](XPopCount.xum) 和私有的 [XCount8](XCount8.xum) 改为静态生成。其余八个成员直接引用原文件。分发源码时需保留相邻的 `std` 目录。切换绑定会改变来源和生成实例名，已有锁需要显式更新。旧编译器应使用原目录。

输入为 1～64 位无符号字，组合输出 `bits(W)` 位的置位数。无时钟、状态和副作用。输入先补零到 64 位，每个字节四对相加，八路小计经平衡树合并，每层保留进位。两版通用综合成本相同，详情见[逐项对照](../../../docs/stage-52public.md)。此绑定没有增加新的公开组件。
