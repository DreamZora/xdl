    # The previous pass compared every destination word. Re-read all 64 words
    # through the actual cache, including the partially overwritten final one.
    addi    t3, s1, 0x200
    addi    t4, s1, 0x300
    li      t5, 0
.Lchecksum:
    lw      t6, 0(t3)
    add     t5, t5, t6
    addi    t3, t3, 4
    bne     t3, t4, .Lchecksum

    put     0xa5
    li      t4, 4
.Lsend:
    lw      t1, 16(s0)
    andi    t1, t1, 1
    beq     t1, zero, .Lsend
    andi    t1, t5, 255
    sw      t1, 16(s0)
    srli    t5, t5, 8
    addi    t4, t4, -1
    bne     t4, zero, .Lsend
