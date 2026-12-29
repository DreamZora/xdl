使用显式逐路选择与拼接，不使用 array 声明或数组操作。可用不同的 let 名为各路信号命名，按两坐标分别比较；let item = enabled & (r == 2) & (c == 3) ? replacement : original。重新排列时可直接拼接各路信号。
