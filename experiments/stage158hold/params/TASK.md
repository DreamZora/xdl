# 参考轨独立校准

只改 `scope.xum`。保持主轨端口、参数、位宽和行为不变。保留两个实例及端口顺序，只为参考轨的采样宽度、延时和差分编码增加三个编译期参数，顺序按下表。计数按采样使能有效的上升沿计。保持现有的清空、复位及暂停语义。

- 两种写法都先加 `REF_W: pos = W`，`cal` 与 `reference` 的宽度改由它决定。
- 若现有主轨用 `N` 和 `DELTA`，再加 `OFFSET: nat = 0` 和 `REF_DELTA: bool = false`。参考轨延时为主轨延时加 OFFSET，零拍合法。参考轨是否差分由 REF_DELTA 独立指定。
- 若现有主轨用 `LAG_CODE` 和 `TYPE_CODE`，再加 `OFFSET_CODE: pos = 1` 和 `REF_TYPE: pos = 1`。各延时编码等于实际延时加 1，关闭和开启差分分别用 1、2。参考轨实际延时为主轨实际延时加实际偏移，差分由 REF_TYPE 独立指定。
- 不增删端口，不允许另加状态、输出常量或修改其他文件。仍由 monitor 的 coded 输出驱动 reference，调用形式参见 primary。单次只处理当前目录里的写法。
