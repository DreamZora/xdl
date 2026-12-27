/* Appended to R6c quiet. s0 is the control base, s1 the data base. */
    .org 0x280, 0
.Lboot:
    lui     s1, 0x80004
    lw      t0, 24(s0)
    andi    t0, t0, 1
    bne     t0, zero, .Lrestart
    li      t0, 0xa5
    sw      t0, 24(s0)
.Lspin:
    jal     zero, .Lspin

.Lrestart:
    sw      zero, 24(s0)
    li      t0, 3
    sw      t0, 20(s0)
    lw      t1, 20(s0)
    sw      zero, 20(s0)
    li      s4, 8
    li      t0, 7
    bne     t0, t1, .Lfinish
    lui     t0, 0xc0804
    sw      t0, 64(s1)
    lw      t0, 512(s1)
    jal     zero, .Lcontinue

    .macro put code
.Lpoll\@:
    lw      t1, 16(s0)
    andi    t1, t1, 1
    beq     t1, zero, .Lpoll\@
    li      t1, \code
    sw      t1, 16(s0)
    .endm

.Lreport:
    li      t0, 1
    bne     s4, t0, .Lfault
    put     0x52
    put     0x38
    put     0x0a
    jal     zero, .Lresult
.Lfault:
    li      t0, 2
    jal     zero, .Lresult
    .org    0x3f0, 0
.Lresult:
    sw      t0, 28(s0)
.Lhalt:
    jal     zero, .Lhalt
