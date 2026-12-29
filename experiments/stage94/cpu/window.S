    .text
    .globl _start
_start:
    addi x1, x0, BASE
    addi x2, x0, 0xa5
    addi x3, x0, 0x36
#if COUNT == 3
    addi x4, x0, 0xcd
#endif
    sb   x2, 0(x1)
    sb   x3, 4(x1)
#if COUNT == 3
    sb   x4, 8(x1)
#endif
    lbu  x5, 4(x1)
    lbu  x6, 4(x1)
    lbu  x7, 0(x1)
    lbu  x8, 0(x1)
#if COUNT == 3
    lbu  x9, 8(x1)
    lbu  x10, 8(x1)
#endif
    add  x11, x5, x7
#if COUNT == 3
    add  x11, x11, x9
#endif
    sw   x11, 256(x0)
    lw   x12, 256(x0)
    lbu  x13, MISS(x0)
