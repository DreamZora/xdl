成组臂：使用 connect src -> dst 完成每一段接口连接。src 是顶层 sink 或子实例 source，dst 是顶层 source 或子实例 sink。例：inst u = leaf() 之后单独写 connect left -> u.a 与 connect u.b -> right。反向字段自动反接。不要再对已连接的端点逐字段赋值。
