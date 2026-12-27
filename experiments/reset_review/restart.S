/* RV32I replacement ROM for the R8 debug top. All branches are PC-relative. */
    .option norvc
    .option norelax
    .text
    .globl _start
_start:
    lui     s0, 2
    lui     s1, 0x80004
    lw      t0, 24(s0)           /* Sticky watchdog cause */
    bnez    t0, warm
    lw      t0, 20(s0)           /* The harness raises gpio_i after external reset */
    bnez    t0, cold

    .macro send byte
    li      t1, \byte
    sw      t1, 16(s0)
    .endm
    send    0x96
    send    0x01
    send    0x5a
    send    0xe3

    addi    s2, s1, 0x40
    addi    s3, s1, 0x200
    li      s4, 253
    sw      s2, 0(s0)
    sw      s3, 4(s0)
    sw      s4, 8(s0)
    li      t1, 165
    li      t2, 1
    sw      t1, 24(s0)           /* Arm the real 64-cycle watchdog */
    nop
    nop
#ifdef LAST_RESPONSE
    nop
    nop
#endif
    sw      t2, 12(s0)
spin:
    j       spin
warm:
    li      t1, 0x4b
    j       resume
cold:
    li      t1, 0xad
resume:
    lw      t0, 16(s0)
    beqz    t0, resume
    sw      t1, 16(s0)

    addi    s2, s1, 0xc0
    addi    s3, s1, 0x340
    li      s4, 5
    sw      s2, 0(s0)
    sw      s3, 4(s0)
    sw      s4, 8(s0)
    li      t1, 1
    sw      t1, 12(s0)
    li      t2, 2
poll:
    lw      t0, 12(s0)
    bne     t0, t2, poll
    sw      t2, 12(s0)
    sw      t1, 28(s0)
    j       spin
