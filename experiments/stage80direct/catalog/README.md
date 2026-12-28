# F54 同源文件的第二个导出入口

`stdlib/native/coding.xdl` 和 `stdlib/std/coding.xdl` 都从同一源文件导出 `XMux`、`XOneHotDecode`。直接试验版新增了一个私有实例，只向后者登记它。在原固定库根上，替换 ColdDecode 的导入键能编译。在 `c8ac4ade` 的试验根上，`native.coding` 报 `E_MODULE`，找不到 `native$coding$$XIndexValid`。原默认签名表检查的是 std 系列，未覆盖这个入口。

只补库描述中的私有依赖。旧的直接版研究用独立入口重建，不能替换旧归档的源摘要。使用者从原 CLI 生成新目录。检查两键下的选字和译码、不可直接访问私有成员、错误版与恢复、实际实例归属和部分未知输入。另一组在 native 键复测 87 档。已安装的 RC2 保持不变。

第三轮下一项独立任务另已封存于 `bc7f2eec`，清单指纹 `49ea7b82068327520876268d3431d0bf150efc95c1964a30ba0b4283a99f4cba`。本次只修复装配，不开启任务，也不追认为旧电路的预登记证据。

## 修复与复测

`6f3f2095` 的默认生成器补全了 `native/coding.xdl` 中的私有项。原试验的复算脚本显式用 `prepare_snapshot` 重建旧清单。[Duo](Duo.xdl) 让两个组件同时处理三路两位数据，观测两个独立的有效位。两个目录键分别从新工程绑定，不能一起导入，两个描述共享物理源文件，仍按原来的单一归属规则拒绝第二个键。

[实测记录](results.json)中，两个键各自在所有 64 个载荷和 4 个下标的组合上通过，含 192 个合法选择和 64 个越界选择。首次构建、缓存命中、干净构建的 IR 与产物在各自键内相符。两个键下私有节点的来源相同，逻辑身份和锁不同。私有文件变化时，默认和锁定模式在有无缓存下分别拒绝，共 8 次，均保持原件和缓存，恢复后可重用。旧快照的 std 调用产生相同 IR，native 调用拒绝。该项只比较已知输入的解释执行。

```sh
python3 -m unittest discover -s experiments/stage80direct -t .
python3 -m experiments.stage80direct.catalog --compiler target/p83build/one/dist/kit/xdl \
  --out target/check-catalog.json
cmp target/check-catalog.json experiments/stage80direct/catalog/results.json
```
