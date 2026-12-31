导入 `import trial.flow`，复用两份 flow.join 和一份 flow.merge，不得自写寄存器。实例在 sync 内使用，按名连接。例如：

```xumi
inst pair_x = flow.join[A = A, B = B](clk = clk, rst = rst,
    valid_a = va, data_a = a, valid_b = vb, data_b = b, ready_out = choose_x.ready_a)
inst choose_x = flow.merge[W = A + B](clk = clk, rst = rst,
    valid_a = pair_x.valid_out, data_a = pair_x.data_out,
    valid_b = 0, data_b = 0, ready_out = take)
```

用 pair_x.ready_a、pair_x.ready_b、pair_x.valid_out 和 pair_x.data_out 取值。join 符合题述配对缓冲，每端一个槽，A 高 B 低，无效数据归零。merge 在同宽两个入口间按题述仲裁，锁定受阻来源，输出同 join 并增加 bit 型 source_b。两者本身均不提供复位期间的组合屏蔽。
