# 八路稳定排序

从仓库根运行。默认键和标签各 4 位；矩阵另测 3 位键、6 位标签。

```sh
xumi project examples/sortnet/xumi.toml --matrix
xumi project examples/sortnet/xumi.toml --emit sv > Sort8.sv
```

每拍送入一组，最低位是第 0 路。只排前 `size_in` 路（0～8），尾部输出清零。
[短向量](short.jsonl)第 3 拍输入键 `[15,1,5,3,15]`、标签 `[15,9,0,7,4]`。
第 5 拍输出键 `[1,3,5,15,15]`、标签 `[9,7,0,15,4]`：同键的两个标签仍保持输入顺序。

[Sort8](Sort8.xum) 用表 `NET` 生成六层比较交换，每两层寄存一次。
[Record](Record.xum) 给每路附加填充标志和原路号；[Exchange](Exchange.xum)
比较这两项和键，标签随记录移动，不参与排序。有效位和长度与记录一起经过三级流水。
有效空组仍拉高 `valid_out`，气泡输出全零；同步高复位丢弃在途和本拍输入。
