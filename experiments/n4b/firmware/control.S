/* s0=DMA, s1=RAM, s2=current base, s3=UART, s4=exit code, s5=job ID,
 * s6=service result, s7=error count, s9=MEIE, s10=saved RAM word, s11=1.
 * IRQ handler uses t0/t1. Mainline preserves those temporaries while waiting. */
    .option norvc
    .option norelax
    .text
    .globl _start, finish, stop, handler

    .macro check offset, expected
    lw      t4, \offset(s2)
    li      t5, \expected
    bne     t4, t5, .Lexit
    .endm

    .macro ack
    li      t1, 2
    sw      t1, 0(s0)
    lw      t0, 0(s0)
    bne     t0, zero, .Lbad
    .endm

_start:
    lui     s0, 2
    lui     s1, 0x80004
    addi    s2, s1, 0
    lui     s3, 1
    li      s5, 1
    li      s7, 0
    li      s11, 1
#if IRQ
    li      t0, 0x80000200
    csrrw   zero, mtvec, t0
    lui     s9, 1
    addi    s9, s9, -2048
    csrrw   zero, mie, s9
    csrrsi  zero, mstatus, 8
#endif
.Ljob:
    li      s4, 2
    sw      s2, 4(s0)
    lw      t4, 4(s0)
    bne     t4, s2, .Lexit
    lw      s10, 0x700(s2)
.Lstart:
    li      s4, 3
    li      s6, 0
    li      t6, 512
    sw      s11, 0(s0)
.Lwait:
    lw      t4, 0x700(s2)
    addi    t4, t4, 1
    sw      t4, 0x700(s2)
    lw      t5, 8(s3)
    bne     t5, s11, .Lexit
#if IRQ
    bne     s6, zero, .Lresult
#else
    lw      s6, 0(s0)
    bne     s6, s11, .Lservice
#endif
    addi    t6, t6, -1
    bne     t6, zero, .Lwait
    jal     zero, .Lexit
#if !IRQ
.Lservice:
    ack
#endif
.Lresult:
    li      s4, 4
#if RETRY
    bne     s7, zero, .Ldone
    li      t4, 4
    bne     s6, t4, .Lexit
    addi    s7, s7, 1
    jal     zero, .Lstart
.Ldone:
#endif
    li      t4, 2
    bne     s6, t4, .Lexit
    sw      s10, 0x700(s2)

    li      s4, 5
    bne     s5, s11, .Lprobe
    check   0x200, 0xffff77bf
    check   0x4b8, 0xfffff3cb
    check   0x500, 0xe21f5a80
    check   0x5ac, 0x6fdbf90e
    jal     zero, .Lsend
.Lprobe:
    check   0x200, 0xffffdcc0
    check   0x4b8, 0xffffe000
    check   0x500, 0xffff2498
    check   0x5ac, 0x21a0fe02
.Lsend:
    li      s4, 6
    lw      t4, 8(s3)
    bne     t4, s11, .Lexit
    addi    t4, s5, 0x30
    sw      t4, 0(s3)
    bne     s5, s11, .Ldrain
    addi    s5, s5, 1
    addi    s2, s1, 0x400
    addi    s2, s2, 0x400
    jal     zero, .Ljob
.Ldrain:
    li      t4, 24
1:
    addi    t4, t4, -1
    bne     t4, zero, 1b
    lw      t4, 8(s3)
    bne     t4, s11, .Lexit
    li      s4, 1
    jal     zero, .Lexit

    .org    0x180, 0
finish:
.Lexit:
    sw      s4, 0(s1)
stop:
    jal     zero, stop

    .org    0x200, 0
handler:
    bne     s6, zero, .Lbad
    csrrs   t0, mcause, zero
    li      t1, 0x8000000b
    bne     t0, t1, .Lbad
    csrrs   t0, mtval, zero
    bne     t0, zero, .Lbad
    csrrs   t0, mip, zero
    bne     t0, s9, .Lbad
    lw      s6, 0(s0)
    ack
    csrrs   t0, mip, zero
    bne     t0, zero, .Lbad
    mret
.Lbad:
    li      s4, 7
    jal     zero, .Lexit
