# 定种子激励与独立计分

在仓库根执行。只需当前 `xdl`、设计源码和试验表；计分使用内置解释器。

```sh
xdl=target/debug/xdl
dir=experiments/stage134equiv/trials
"$xdl" verify stimulus examples/adder/next.xdl --seed 2501 --count 5
"$xdl" verify score examples/adder/next.xdl --trials "$dir/adder.json"
"$xdl" verify score examples/elastic/next.xdl --trials "$dir/elastic.json"
```

[加法器](adder.json)从同一种子重建这五组输入。输入进位在第 2、5 组触发监测，
输出进位在第 4、5 组命中。计分用表中的独立预期，不从被测设计推导正确答案。

[单槽缓冲](elastic.json)改用四拍手写输入。第 2 拍写入 5，第 3 拍阻塞时尝试写入 7，
第 4 拍在复位沿前仍应读到 5，沿后清空。阻塞时误写会先在第 3 拍沿后造成
`first.difference`，再在第 4 拍沿前产生 `first.equivalence` 和 `first.assertion`。
即使把参考值也改为 7，保持断言仍会根据前一拍实测值报错。

## 如何写试验表

- `frames` 按采样顺序排列，至少一组。每组 `inputs` 写完整数据引脚（包括复位，不含时钟）。
  也可省去全部 `inputs`，在顶层提供 `seed`。按引脚名字典序生成二态位串，首拍强制复位，
  后续每拍复位概率为 1/16。非负 64 位整数种子沿用[第 25 阶段](../../../docs/stage-25.md)
  的 MT19937 取位顺序；相同设计和种子增大 `--count` 不改变前缀。
- 每组 `after` 写完整的沿后或组合输出预期。同步电路从第 2 拍起还要写完整的 `before`；
  首拍和组合电路省略它或写 `null`。引脚值为位宽内的无符号十进制整数。
- `monitor.when` 是触发条件，空对象表示每个可观察样本都触发。组合只在 `after` 检查，
  同步只在 `before` 检查，不能引用本拍未来的沿后值。`monitor.check` 至少指定一个输出名，
  以这个观察时刻的实测值和给定值比较。右侧也可写 `"expected"` 引用该引脚同相位的参考值。
- `coverage` 为一个或多个具名覆盖箱，分别统计首次命中的拍号和命中数。每箱至少一个条件。
  一个对象内的所有相等条件都要成立。触发与覆盖的左侧是 `inputs.引脚`、`before.输出`
  或 `after.输出`。右侧可写整数或同宽引脚名。加 `previous.` 读取上一拍；
  缺少历史时条件不触发、不计命中，已触发的检查若缺少历史则报告 `unknown`。
- 首拍编号为 1。`sampled`（退出 0）只表示这些样本符合预期。参考差异或断言失败为
  `failed`（1）；输入错误为 `error`（2）；未触发或漏箱为 `uncovered`（3）；
  无法判定为 `unknown`（5）。`missing` 列出漏箱，不用命中率代替断言结论。

## 开发复核

```sh
cargo test --locked --test verify_trials
python3 -m experiments.stage134equiv.trials.compare target/debug/xdl
```

第二条仅在开发机用 Python 3.10+ 对照历史序列和独立模型。种子 2501、2502、2503
在加法器、单槽缓冲和告警面板上共 15,360 组激励逐项相同。其中加法器 12,288 组、
单槽缓冲 1,536 拍还逐项核对参考输出、触发、断言和覆盖统计。告警面板仅对照激励；
试验表支持引脚相等条件，不执行自定义回调或掩码运算。
