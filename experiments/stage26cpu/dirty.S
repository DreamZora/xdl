/* R8, little-endian RV32I. Both boots enter from the reset vector. */
    .option norvc
    .option norelax
    .text
    .globl _start
_start:
    lui     s0, 2
    lui     s1, 0x80004
    addi    s1, s1, 0x40
    lw      t0, 24(s0)
    bnez    t0, resume            /* Watchdog cause */
    lw      t0, 20(s0)
    bnez    t0, resume            /* GPIO high on second external boot */

    li      t1, 0x10203040
    li      t2, 0x89abcdef
    li      t3, 0x55aa33cc
    li      t4, 0x76543210
    sw      t1, 0(s1)
    sw      t2, 4(s1)
    sw      t3, 8(s1)
    sw      t4, 12(s1)
    lw      a0, 0(s1)
    lw      a1, 4(s1)
    lw      a2, 8(s1)
    lw      a3, 12(s1)

    lw      t0, 20(s0)
    beqz    t0, arm
    lw      a4, 256(s1)           /* Same bank as 0x80004040, distinct tag */
arm:
    li      t0, 165
    sw      t0, 24(s0)
spin:
    j       spin
resume:
    lw      a0, 0(s1)
    lw      a1, 4(s1)
    lw      a2, 8(s1)
    lw      a3, 12(s1)
    li      t0, 1
    sw      t0, 28(s0)
    j       spin
