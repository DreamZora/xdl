/* RV32I/Zicsr. s0 = IO, s1 = EXIT, s2 = log cursor, s3 = result.
 * The test has a single hart with no nested service. No stack or runtime. */
    .option norvc
    .option norelax
    .text
    .globl _start, resume, stop, handler
_start:
    lui     s0, IO_PAGE
    lui     s1, 0x80000
    addi    t0, s1, 0x200
    csrrw   zero, mtvec, t0
    addi    s1, s1, 0x400
    addi    s2, s1, 4
    addi    s3, zero, 2
    addi    s4, s1, 28              /* end of three external records */
    addi    s5, s1, 44              /* end of five records */
    lui     s6, 1
    addi    s6, s6, -0x778          /* MEIE | MTIE | MSIE */
    lui     s7, 0x80000
    csrrw   zero, mie, s6
    csrrs   t0, mie, zero
    bne     t0, s6, .Lexit
    addi    s8, zero, 3
    sw      s8, 0x70(s0)
    addi    t0, zero, 1
    sw      t0, 0x90(s0)
    addi    t0, zero, -1
    sw      t0, 0x88(s0)            /* RV32 safe update of mtimecmp */
    sw      zero, 0x8c(s0)
    addi    t0, zero, 128
    sw      t0, 0x88(s0)
    addi    t0, zero, 0x41
    sw      t0, 0(s0)
    addi    t2, zero, 16
.Lwait:
    lw      t0, 0x74(s0)            /* both UART and GPIO before unmask */
    bne     t0, s8, .Lretry
    csrrs   t1, mip, zero
    beq     t1, s6, .Lready
.Lretry:
    addi    t2, t2, -1
    bne     t2, zero, .Lwait
    jal     zero, .Lexit
.Lready:
    addi    s3, zero, 3
    jal     zero, .Ldispatch

    .org    0xfc, 0
.Ldispatch:
#if POLLING
    jal     zero, handler
#else
    csrrsi  zero, mstatus, 8
#endif
resume:
    bne     s2, s5, .Lexit
    csrrs   t0, mip, zero
    bne     t0, zero, .Lexit
    lw      t0, 0x7c(s0)
    bne     t0, zero, .Lexit
    lw      t0, 0x74(s0)
    bne     t0, zero, .Lexit
    addi    s3, zero, 1
.Lexit:
    sw      s3, 0(s1)
stop:
    jal     zero, stop

    .org    0x200, 0
handler:
#if POLLING
    /* Select the highest pending class without enabling interrupts. */
    csrrs   t1, mip, zero
    srli    t2, t1, 11
    addi    t0, zero, 11
    bne     t2, zero, .Lservice
    andi    t2, t1, 8
    addi    t0, zero, 3
    bne     t2, zero, .Lservice
    andi    t2, t1, 128
    addi    t0, zero, 7
    beq     t2, zero, .Lexit
#else
    csrrs   t0, mcause, zero
    bge     t0, zero, .Lexit        /* no synchronous exception expected */
    xor     t0, t0, s7
    csrrs   t1, mepc, zero
    addi    t2, s7, 0x100
    bne     t1, t2, .Lexit
    csrrs   t1, mtval, zero
    bne     t1, zero, .Lexit
#endif
.Lservice:
    bgeu    s2, s5, .Lexit          /* bound repeated source delivery */
    addi    t1, zero, 0
    bgeu    s2, s4, .Llocal
    addi    t2, zero, 11
    bne     t0, t2, .Lexit
    lw      t1, 0x78(s0)            /* claim */
    addi    t2, s1, 4
    bne     s2, t2, .Lgpio
    addi    t2, zero, 1
    bne     t1, t2, .Lexit
    lw      t3, 4(s0)               /* clear level before completion */
    addi    t2, zero, 0x5a
    bne     t3, t2, .Lexit
    sw      t3, 44(s1)
    jal     zero, .Lcomplete
.Lgpio:
    addi    t2, zero, 2
    bne     t1, t2, .Lexit
.Lcomplete:
    sw      t1, 0x78(s0)
    jal     zero, .Lrecord
.Llocal:
    bne     s2, s4, .Ltimer
    addi    t2, zero, 3
    bne     t0, t2, .Lexit
    sw      zero, 0x90(s0)
    jal     zero, .Lrecord
.Ltimer:
    addi    t2, zero, 7
    bne     t0, t2, .Lexit
    addi    t2, zero, -1
    sw      t2, 0x88(s0)
    sw      t2, 0x8c(s0)
    sw      t2, 0x88(s0)
.Lrecord:
    sw      t0, 0(s2)
    sw      t1, 4(s2)
    addi    s2, s2, 8
#if POLLING
    bne     s2, s5, handler
    jal     zero, resume
#else
    mret
#endif
