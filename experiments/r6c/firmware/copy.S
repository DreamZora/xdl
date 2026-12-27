/* RV32I/Zicsr, no ABI stack. s0=control, s1=data, s2=src, s3=dst,
 * s4=exit code, s5=interrupts, s6=errors, s7=completed, s8=race count.
 * t0-t3 are reserved for the handler until the final MRET. */
    .option norvc
    .option norelax
    .text
    .globl _start, stop, handler, finish
_start:
    lui     s0, 2
    lui     s1, 0x80004
    addi    s2, s1, 0x40
    addi    s3, s1, 0x200
    li      s4, 2
    li      s5, 0
    li      s6, 0
    li      s7, 0
    li      s8, 0
    li      t0, 0x80000200
    csrrw   zero, mtvec, t0
    lui     s9, 1
    addi    s9, s9, -2048          /* external interrupts only */
    csrrw   zero, mie, s9
    csrrsi  zero, mstatus, 8
    sw      s2, 0(s0)
    sw      s3, 4(s0)
    li      t4, 253
    sw      t4, 8(s0)
    li      t4, 1
    sw      t4, 12(s0)

.Lwait:
#if RACE
    lw      t4, 0x3f8(s1)
    addi    t4, t4, 1
    sw      t4, 0x3f8(s1)
    addi    s8, s8, 1
    bne     t4, s8, .Lfinish
#else
    lw      t4, 12(s0)              /* traffic only, never a completion test */
#endif
    beq     s7, zero, .Lwait

    li      s4, 3
    li      t0, 1 + RETRY
    bne     s5, t0, .Lfinish
    li      t0, RETRY
    bne     s6, t0, .Lfinish
    csrrs   t0, mstatus, zero
    li      t1, 0x1888              /* MPP=M, MPIE and MIE restored */
    bne     t0, t1, .Lfinish

    li      s4, 4
    li      t0, 0xc0804000
    li      t1, 0x01010101
    addi    t2, s1, 0x13c
.Lpairs:
    lw      t3, 0(s2)
    lw      t4, 0x1c0(s2)
    bne     t3, t0, .Lfinish
    bne     t4, t0, .Lfinish
    add     t0, t0, t1
    addi    s2, s2, 4
    bne     s2, t2, .Lpairs

    li      s4, 5
    lw      t3, 0(s2)
    lw      t4, 0x1c0(s2)
    bne     t3, t0, .Lfinish
    li      t0, 0x3cc3a53f          /* last destination strobe is 0001 */
    bne     t4, t0, .Lfinish
    li      s4, 6
    li      t0, 0x3cc3a55a
    lw      t1, 0x03c(s1)
    bne     t1, t0, .Lfinish
    lw      t1, 0x140(s1)
    bne     t1, t0, .Lfinish
    lw      t1, 0x1fc(s1)
    bne     t1, t0, .Lfinish
    lw      t1, 0x300(s1)
    bne     t1, t0, .Lfinish
    sw      s5, 0x3f0(s1)
    sw      s6, 0x3f4(s1)
    li      s4, 1
    jal     zero, finish

    .org    0x180, 0
finish:
.Lfinish:
    sw      s4, 0x3fc(s1)
stop:
    jal     zero, stop

    .org    0x200, 0
handler:
    bne     s7, zero, .Lbad
    csrrs   t0, mcause, zero
    li      t1, 0x8000000b
    bne     t0, t1, .Lbad
    csrrs   t0, mtval, zero
    bne     t0, zero, .Lbad
    csrrs   t0, mip, zero
    bne     t0, s9, .Lbad
    lw      t0, 12(s0)
    li      t1, 2                   /* normal completion */
#if RETRY
    bne     s5, zero, .Lcheck
    li      t1, 4                   /* first write landed despite SLVERR */
    addi    s6, s6, 1
.Lcheck:
#endif
    bne     t0, t1, .Lbad
    addi    s5, s5, 1
    li      t2, 2
    sw      t2, 12(s0)              /* clear IRQ before returning or retrying */
    lw      t0, 12(s0)
    bne     t0, zero, .Lbad
    csrrs   t0, mip, zero
    bne     t0, zero, .Lbad
#if RETRY
    beq     t1, t2, .Ldone
    li      t0, 1
    sw      t0, 12(s0)              /* keep original src, dst and length */
    mret
.Ldone:
#endif
    li      s7, 1
    mret
.Lbad:
    li      s4, 7
    jal     zero, finish
