用原生有符号数组，不额外实例化模块。模块体开头可声明 array Grid[2, 5]: sint[3]。let grid = Grid(raw) 以低位为 (0,0) 按行优先重解等宽 uint，let chosen = grid[r][c] 同时接受常量和动态 uint 坐标，得到 sint[3]；动态越界得到零。in_bounds(grid, r, c) 给出坐标是否有效，类型 bit。
