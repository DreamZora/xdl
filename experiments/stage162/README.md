# 第 162 阶段：只改一个实例，还是改两个调用方

起点 `becf9812`。使用第 156 阶段普通程序 `4a0af7b5`，从本目录执行：

```sh
"$x" panel.xdl --lib capture.xdl --lib monitor.xdl --sim start.jsonl
"$x" panel.xdl --lib capture.xdl --lib monitor.xdl --sim local.jsonl
"$x" panel.xdl --lib capture.xdl --lib monitor.xdl --sim shared.jsonl
```

原工程通过 4 拍。第二、三条均在第 2 拍沿后失败：分别是 `right`、`left` 应为 0，实际 1。旧 `editor` 只有排版和 LSP，没有按实例或端口生成这些草稿的入口。

- [单处](local.json)：只反转右路的有效电平。左路和监视器端口不变，寄存器仍为两个一位值。
- [共享](shared.json)：两路各有独立的高有效同步清空。新端口要在两个调用点接好，局部选择写在寄存器更新前。交换同宽的清空线仍能编译，但违反接线合同，行为也在第 2 拍出错。
- 两种方案都要求沿前观察上次状态，复位优先；更新后 `any` 是两个输出的或。使用分开的原始工程，撤回后必须还原全部字节和原有行为。保留注释、换行、未改文件；过期版本、重名、遗漏调用、未展开分支和不可修改的依赖须拒绝整批变更。
