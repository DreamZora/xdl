# 参数化组合电路

从仓库根验证两个模块和两组边界参数：

```sh
target/release/xumi project examples/native/xumi.toml --matrix
```

## 按模式归约一组数据

[BlockFold](BlockFold.xum) 把输入拆成 N 个 W 位数，最低位一组是第 0 路。`array_collect` 把每路输入与共同的模式组合成记录，`array_reduce` 两两合并成树。整个路径没有寄存器，`dst.ready` 直接传回 `src.ready`。

```sh
target/release/xumi examples/native/BlockFold.xum --sim examples/native/short.jsonl
```

[默认输入](short.jsonl) `0xC72` 拆成 2、7、12。模式 0、1、2 分别求最小值 2、最大值 12、异或值 9。模式 3 只置结果最高位，得到 16；`src.valid=0` 时连故障位一起清零。[17 路单比特输入](wide_fold.jsonl)检查最后一路是否真正参与了归约。

## 统计置位数

[CountTop](CountTop.xum) 调用标准库的 `coding.pop_count`。编译期用 `$uint_bits(W)` 给计数结果留足表示 W 的位数。下面三项依次覆盖最高位、最高和最低位、全部 65 位：

```sh
target/release/xumi examples/native/CountTop.xum --library-root stdlib -P W=65 \
  --sim examples/native/wide_count.jsonl
```
