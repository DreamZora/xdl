# 五个货位都满时，先加 52，再试 53

每个货位 4 位，五项全满共 75。表计最大值为 127，所以下列两行都显示 127，只有第二行报警。从仓库根运行，只需 `xumi` 和显式传入的试验库；`5×4` 不在冻结组件的覆盖标注内，预期收到 NOTICE。

```sh
target/release/xumi experiments/stage140mathhold/library/shelf.xum \
  --library-root experiments/stage140math/lib --sim - <<'JSON'
{"inputs":{"weights":1048575,"occupied":31,"base":52},"expect":{"increment":75,"meter":127,"clipped":0}}
{"inputs":{"weights":1048575,"occupied":31,"base":53},"expect":{"increment":75,"meter":127,"clipped":1}}
JSON
```

## 重放第三、四轮

宿主需要 Python 3.11+、Linux x86-64、bubblewrap、Icarus Verilog 12.0、vvp 和 Yosys 0.52。每个 `xumi` 进程只挂载可执行程序、系统运行库、当前工程与输入。两份原始答卷和显式电路与[独立整数预期](oracle.py)分别比较。两种 RTL 各自按对应模式单独解析再加测试台，两种 RTLIL 经 Yosys 输出 Verilog，四种输出再各做一次 `synth -flatten -noabc` 并回放。

```sh
python3 -B -m experiments.stage140mathhold target/release/xumi >target/math-hold.json
diff -u experiments/stage140mathhold/results.json target/math-hold.json

# 使用已安装的标准库目录时，仅替换 import 的逻辑键。
python3 -B -m experiments.stage140mathhold target/release/xumi --std-root stdlib >target/math-std.json
sed 's/trial\.numeric/std.numeric/g' experiments/stage140mathhold/results.json | diff -u - target/math-std.json
```

[预登记](../through142/README.md)与[独立判据](PLAN.md)的时序、题面、参数和[结果](results.json)见[第三、四轮记录](../../docs/stage-140-math-hold.md)。
