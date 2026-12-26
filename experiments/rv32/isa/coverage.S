.option norvc
.section .text
.globl _start
_start:
    lui   x31, 0x80001
    addi  x30, x31, -2048
    lui   x1, 0x80000
    addi  x2, x0, -1
    addi  x3, x0, 1
    addi  x4, x0, 63
    add   x5, x1, x1
    sub   x6, x1, x3
    slt   x7, x1, x0
    sltu  x8, x1, x0
    slti  x9, x2, -2048
    sltiu x10, x3, -1
    xor   x11, x1, x2
    xori  x12, x1, -1
    or    x13, x1, x4
    ori   x14, x3, -2048
    and   x15, x1, x6
    andi  x16, x2, 2047

    // Register shifts use only the low five bits of 63.
    sll   x17, x3, x4
    srl   x18, x1, x4
    sra   x19, x1, x4
    slli  x20, x3, 31
    srli  x21, x1, 31
    srai  x22, x1, 31

    // Every branch takes the second path only. Signed and unsigned order
    // differ for x1=INT_MIN and x3=1. A wrong path touches the sentinel.
    beq   x1, x3, fail
    beq   x1, x17, 1f
    sw    x0, 4(x30)
1:  bne   x1, x17, fail
    bne   x1, x3, 2f
    sw    x0, 4(x30)
2:  blt   x3, x1, fail
    blt   x1, x3, 3f
    sw    x0, 4(x30)
3:  bge   x1, x3, fail
    bge   x3, x1, 4f
    sw    x0, 4(x30)
4:  bltu  x1, x3, fail
    bltu  x3, x1, 5f
    sw    x0, 4(x30)
5:  bgeu  x3, x1, fail
    bgeu  x1, x3, 6f
    sw    x0, 4(x30)

    // Clear the low target bit, reading x24 before overwriting it.
6:  jal   x23, 7f
    sw    x0, 4(x30)
7:  auipc x24, 0
    jalr  x24, 13(x24)
    sw    x0, 4(x30)

    // Preserve byte zero. Update the high half and byte one via negative offsets.
    addi  x25, x30, 4
    addi  x26, x0, -128
    sh    x26, -2(x25)
    addi  x27, x0, 165
    sb    x27, -3(x25)
    fence rw, rw
    lb    x28, 1(x30)
    lbu   x29, 1(x30)
    lh    x5, 2(x30)
    lhu   x6, 2(x30)
    lw    x7, 0(x30)
    // Exercise the equality boundary, load/base alias and a wrapping AUIPC.
    bge   x3, x3, 8f
    sw    x0, 4(x30)
8:  bltu  x3, x3, fail
    blt   x3, x3, fail
    bgeu  x3, x3, 9f
    sw    x0, 4(x30)
9:  auipc x12, 0x80000
    addi  x13, x30, 0
    lb    x13, 1(x13)
    // The backwards JAL must sign-extend. Both paths skip the failure store.
    jal   x0, 2f
1:  jal   x0, 3f
2:  jal   x14, 1b
    sw    x0, 4(x30)
3:  add   x15, x14, x23  // Consume both links after writeback.
    sw    x7, -512(x31)
    sw    x3, -256(x31)
.globl stop
stop:
    jal x0, stop
fail:
    sw x0, 4(x30)
    jal x0, fail

.section .data
    .word 0x1234567f, 0x55aa55aa
