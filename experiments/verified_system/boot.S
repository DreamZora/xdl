    .section .text
    .globl _start
_start:
    lui x1, 0x80000
    lui x2, 0x40000
    lw x3, 1020(x1)      # Survives reset
    sw x3, 0(x2)         # APB output
    lw x4, 4(x2)         # Physical switches
    lw x5, 896(x1)       # Initialized data
    xor x6, x5, x4
    sw x6, 1020(x1)
    sb x4, 1021(x1)      # Byte lane 1
    sh x3, 1022(x1)      # Upper half
    lw x7, 1020(x1)
    addi x8, x0, 3
loop:
    addi x7, x7, 7
    addi x8, x8, -1
    bne x8, x0, loop
    sw x7, 0(x2)
    lw x9, 0(x2)         # GPIO latch readback
    sw x9, 1016(x1)
    lw x10, 1016(x1)
    ebreak
