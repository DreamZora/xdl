直接修改 TOML。depth 指行数，read_width 与 write_width 指每读写口的位宽，readers 和 writers 为端口数，mask_grain 为单个写使能位控制的位数；policy="arbitrate" 表示轮询。地址位数、总线和掩码宽、存储副本数由这些值确定。
