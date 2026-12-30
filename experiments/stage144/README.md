# F74：逐字节选写完整和

从仓库根运行 `python3 -m experiments.stage144.baseline "$jit"`，指定带 ORC 的静态程序。只需宿主 Python 3.10+ 标准库。按[公开判据](../../docs/language-feedback.md#f74-独立的数组更新产生整宽中间值)计算 128、512、520 位各 400 拍，含沿前和沿后。输出为字节数、实际引擎、拍数和整宽中间线数。旧程序为 `3f2e46a8`；加 `--source FILE` 检查相同端口及参数的其他实现。
