# 从诊断查到可运行的电路

[第 156 阶段](../../docs/ai-edit-efficiency.md)的例子里，两个首稿都照用了常量函数的参数类型，接着又违反了声明顺序。保留三份短输入和与源码无关的引脚预期，核对示例能否消除同类问题。先从仓库根复现：

```sh
d=experiments/stage157
for n in flag order sign; do
    "$x" "$d/$n.xdl" --sim "$d/$n.jsonl"
done
"$x" explain syntax
```

基线 `x` 为 `4a0af7b5` 的普通或静态 ORC 优化程序。两套程序各得到下列三条诊断，`explain syntax` 均报 `unexpected argument syntax`。以下位置和修法仅针对基线；后续版本如已支持原写法，应按相同引脚预期直接通过。

| 工程 | 基线首错 | 行为要求与可行修法 |
| --- | --- | --- |
| [flag](flag.xdl) | 1:19 `E_SYNTAX`，模块要求 `pos` | 默认直通，第二档取反。头部改成 `FLAG: pos = 1`，调用改用 `changed(FLAG - 1)`，常量函数仍可接收零 |
| [order](order.xdl) | 5:9 `E_SYNTAX`，`let` 太晚 | 上升沿存一位，复位清零。把 `let` 移至 `next` 前，两个非复位沿的沿前和沿后读数应不同 |
| [sign](sign.xdl) | 2:18 `E_TYPE`，同宽但异号 | 按四位补码比较，两侧位型保持不变。把右侧改为 `as_sint(b)`，0 小于 −1 为假，−1 小于 0 为真 |

两套基线都用默认解释器核对了改稿：默认配置分别通过 2、3、3 拍。
