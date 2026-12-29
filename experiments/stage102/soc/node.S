    .option norvc
    .option norelax
    .text
    .globl _start
_start:
    lui     s0, 1
    lw      t0, 0(s0)       # Each blocking read consumes one byte.
    li      t1, 0xa5
    bne     t0, t1, fail
    lw      s1, 0(s0)
    .macro append shift
    lw      t0, 0(s0)
    slli    t0, t0, \shift
    or      s1, s1, t0
    .endm
    append  8
    append  16
    append  24
    sw      s1, 4(s0)
    li      t0, 0x44fc0de0
    bne     t0, s1, fail
    li      t0, 1
    sw      t0, 8(s0)
    j       halt
fail:
    li      t0, 2
    sw      t0, 8(s0)
halt:
    j       halt
