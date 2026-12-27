/* One RV32I program, two independent images. s0=accelerator, s1=RAM,
 * s2=current half, s3=task ID, s4=exit code, s5=UART, s6=INT8 window.
 * No stack, calls or runtime. All MMIO writes await the bridge response. */
    .option norvc
    .option norelax
    .text
    .globl _start, stop, finish

/* t0 points into RAM, t1 into the accelerator. Stop before the partial word. */
    .macro upload words
    addi    t2, t0, ((\words / 8) * 32)
1:
    .set i, 0
    .rept 8
    lw      t3, (4*i)(t0)
    sw      t3, (4*i)(t1)
    .set i, i+1
    .endr
    addi    t0, t0, 32
    addi    t1, t1, 32
    bne     t0, t2, 1b
    .set i, 0
    .rept (\words % 8)
    lw      t3, (4*i)(t0)
    sw      t3, (4*i)(t1)
    .set i, i+1
    .endr
    addi    t0, t0, (4*i)
    addi    t1, t1, (4*i)
    .endm

/* Read 25 groups of seven elements in index order, including the last one. */
    .macro download store, stride
    addi    t2, t0, 700
1:
    .set i, 0
    .rept 7
    lw      t3, (4*i)(t0)
    \store  t3, (\stride*i)(t1)
    .set i, i+1
    .endr
    addi    t0, t0, 28
    addi    t1, t1, (7*\stride)
    bne     t0, t2, 1b
    .endm

_start:
    lui     s0, 0x40000
    lui     s1, 0x80001
    addi    s2, s1, 0
    li      s3, 1
    lui     s5, 1
    lui     s6, 0x40001
    addi    s6, s6, -2048
    li      s7, 2
.Ljob:
    li      s4, 2
    sw      s3, 12(s0)
    lw      t0, 12(s0)
    bne     t0, s3, .Lexit
    addi    t0, s2, 0x40
    addi    t1, s0, 0x100
    upload  47
    lbu     t3, 0(t0)
    sb      t3, 0(t1)
    addi    t0, s2, 0x100
    addi    t1, s0, 0x200
    upload  33
    lw      t3, 0(t0)
    slli    t3, t3, 8
    srli    t3, t3, 8
    sw      t3, 0(t1)

    li      s4, 3
    li      t1, 1
    sw      t1, 0(s0)
    li      t2, 512
.Lpoll:
    lw      t0, 4(s0)
    beq     t0, s7, .Ldone
    bne     t0, t1, .Lexit
    addi    t2, t2, -1
    bne     t2, zero, .Lpoll
    jal     zero, .Lexit
.Ldone:
    li      s4, 4
    lw      t0, 8(s0)
    bne     t0, s3, .Lexit
    lw      t0, 16(s0)
    bne     t0, s3, .Lexit

    addi    t0, s0, 0x400
    addi    t1, s2, 0x200
    download sw, 4
    addi    t0, s6, 0
    addi    t1, s2, 0x500
    download sb, 1

    li      s4, 5
    sw      s7, 0(s0)
    lw      t0, 4(s0)
    bne     t0, zero, .Lexit
    li      s4, 6
    li      t2, 16
.Luart:
    lw      t0, 8(s5)
    andi    t0, t0, 1
    bne     t0, zero, .Lsend
    addi    t2, t2, -1
    bne     t2, zero, .Luart
    jal     zero, .Lexit
.Lsend:
    addi    t0, s3, 0x30
    sb      t0, 0(s5)
    beq     s3, s7, .Ldrain
    addi    s3, s3, 1
    addi    s2, s1, 0x400
    addi    s2, s2, 0x400
    jal     zero, .Ljob
.Ldrain:
    /* TX-ready means FIFO space. Allow 48 retired instructions for 40 clocks. */
    li      t0, 24
1:
    addi    t0, t0, -1
    bne     t0, zero, 1b
    li      s4, 1
finish:
.Lexit:
    sw      s4, 0(s1)
stop:
    jal     zero, stop
