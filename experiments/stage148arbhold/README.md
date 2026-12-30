# 分投货品，再收齐各工位的封箱单

从仓库根执行。宿主 Python 3.10+、Icarus Verilog、vvp、Yosys；引擎只读取工程和向量。参数 `--jit` 要求传入支持 LLVM ORC 的程序，`--simulation-only` 跳过外部硬件工具。

```sh
python3 -B -m experiments.stage148arbhold target/release/xdl
```

[判据](plan.md)与[独立模型](oracle.py)固定轮转顺序及收据位序。[第三轮起点](plain/packing.xdl)的同步复位期间，调用方须同时撤下 `online`。每次实际接受按时钟上升前有效的来源位计算。选中后遇到背压不能因新申请改选。[改线任务](TASK.md)与[公开检查](public.jsonl)用于第四轮，原稿应在第 3 个事件失败。
