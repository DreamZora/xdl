# F54 同源文件的第二个导出入口

`stdlib/native/coding.xdl` 和 `stdlib/std/coding.xdl` 都从同一源文件导出 `XMux`、`XOneHotDecode`。直接试验版新增了一个私有实例，只向后者登记它。在原固定库根上，替换 ColdDecode 的导入键能编译。在 `c8ac4ade` 的试验根上，`native.coding` 报 `E_MODULE`，找不到 `native$coding$$XIndexValid`。原默认签名表检查的是 std 系列，未覆盖这个入口。

只补库描述中的私有依赖。旧的直接版研究用独立入口重建，不能替换旧归档的源摘要。使用者从原 CLI 生成新目录。检查两键下的选字和译码、不可直接访问私有成员、错误版与恢复、实际实例归属和部分未知输入。另一组在 native 键复测 87 档。已安装的 RC2 保持不变。

第三轮下一项独立任务另已封存于 `bc7f2eec`，清单指纹 `49ea7b82068327520876268d3431d0bf150efc95c1964a30ba0b4283a99f4cba`。本次只修复装配，不开启任务，也不追认为旧电路的预登记证据。
