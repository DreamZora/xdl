/* R6a.1, single hart, no ABI, stack or runtime. s1 holds EXIT and s2
 * advances over the trap log. The handler clobbers only t0..t3 and s2. */
    .option norvc
    .option norelax
    .text
    .globl _start, stop, handler
_start:
    lui     s0, IO_PAGE
    lui     s1, 0x80000
    addi    t0, s1, 0x203
    csrrw   zero, mtvec, t0       /* direct only, low bits discarded */
    addi    s1, s1, 0x400
    addi    s2, s1, 4
    addi    s3, zero, 2           /* failure stage */
    addi    s4, zero, 1           /* fetch access fault, also success */
    addi    s5, zero, 0x35a       /* destination of faulting operations */
    addi    s6, zero, 0x35a
    lui     s7, 0x40000           /* unmapped on AXI */
    addi    s8, zero, 0           /* zero value, nonzero rs1 number */
    csrrsi  zero, mstatus, 8

    /* Chain all six CSR operations and check the pre-write values. */
    csrrwi  t0, mscratch, 15
    bne     t0, zero, .Lfail
    csrrci  t0, mscratch, 3
    addi    t1, zero, 15
    bne     t0, t1, .Lfail
    csrrsi  t0, mscratch, 1
    addi    t1, zero, 12
    bne     t0, t1, .Lfail
    csrrw   t0, mscratch, s6
    addi    t1, zero, 13
    bne     t0, t1, .Lfail
    csrrs   t0, mscratch, s4
    bne     t0, s6, .Lfail
    csrrc   t0, mscratch, s4
    addi    t1, s6, 1
    bne     t0, t1, .Lfail
    csrrs   t0, mscratch, zero
    bne     t0, s6, .Lfail
    csrrci  t0, mhartid, 0        /* read-only, suppressed write */
    bne     t0, zero, .Lfail

    addi    s3, zero, 3
    .word   0xffffffff
    csrrs   s5, 0x7c0, zero       /* unknown CSR */
    csrrs   s5, mhartid, s8       /* write attempted even though x24=0 */
    csrrw   zero, mhartid, zero   /* suppress read only */
    ecall
    ebreak
    bne     s5, s6, .Lfail

    addi    s3, zero, 4
    jal     s5, 2
    jalr    s5, 3(s1)             /* target bit 0 cleared before check */
    lw      s5, 1(s1)
    sw      s6, 2(s1)
    bne     s5, s6, .Lfail

    addi    s3, zero, 5
    lb      s5, 3(s7)             /* DECERR, mtval retains byte lane */
    sh      s6, 2(s7)
    lw      s5, 0x300(s0)         /* SLVERR, unassigned APB slot */
    sb      s6, 0x24(s0)          /* PWM duty requires full word */
    lw      t0, 0x24(s0)
    bne     t0, zero, .Lfail
    bne     s5, s6, .Lfail
    jalr    ra, 0(s7)             /* committed jump, then fetch fault */

    addi    s3, zero, 6
    addi    t0, zero, 0x41
    sb      t0, 0(s0)
    addi    t2, zero, 16
.Lpoll:
    lw      t0, 8(s0)
    andi    t0, t0, 2
    bne     t0, zero, .Lreceive
    addi    t2, t2, -1
    bne     t2, zero, .Lpoll
    jal     zero, .Lfail
.Lreceive:
    lb      s5, 4(s0)             /* rejected before AXI */
    lw      t0, 4(s0)             /* first retirement after MRET */
    addi    t1, zero, 0x5a
    bne     t0, t1, .Lfail
    bne     s5, s6, .Lfail

    addi    s3, zero, 7
    addi    t0, s1, 260           /* EXIT + 4 + 16 records of 16 bytes */
    bne     s2, t0, .Lfail
    csrrs   t0, mstatus, zero
    lui     t1, 2
    addi    t1, t1, -0x778        /* MPP=M, MPIE=MIE=1 */
    bne     t0, t1, .Lfail
    addi    s3, zero, 1
.Lfail:
    sw      s3, 0(s1)
stop:
    jal     zero, stop

    .org    0x200, 0
handler:
    csrrs   t0, mepc, zero
    csrrs   t1, mcause, zero
    csrrs   t2, mtval, zero
    csrrs   t3, mstatus, zero
    sw      t0, 0(s2)
    sw      t1, 4(s2)
    sw      t2, 8(s2)
    sw      t3, 12(s2)
    addi    s2, s2, 16
    addi    t0, t0, 7             /* skip instruction, mepc ignores low bits */
    bne     t1, s4, .Lreturn
    addi    t0, ra, 0             /* unmapped PC+4 would fault again */
.Lreturn:
    csrrw   zero, mepc, t0
    mret
