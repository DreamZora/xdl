/* No runtime, stack or interrupts. EXIT = 1 on success or the first failed
 * stage in s2. Polls are bounded even if a peripheral never becomes ready. */
    .option norvc
    .option norelax
    .text
    .globl _start, stop

    .macro poll offset, mask, branch=bne
    addi t2, zero, 16
1:  lw   t0, \offset(s0)
    andi t1, t0, \mask
    \branch t1, zero, 2f
    addi t2, t2, -1
    bne  t2, zero, 1b
    jal  zero, .Lfail
2:
    .endm

_start:
    lui  s0, IO_PAGE
    lui  s1, 0x80000
    addi s1, s1, 0x400
    addi s2, zero, 2
    addi t0, zero, 0x321
    sw   t0, 4(s1)
    lw   t1, 4(s1)
    beq  t0, t1, .Luart
.Lfail:
    sw   s2, 0(s1)
    jal  zero, 0

.Luart:
    addi s2, zero, 3
    poll 0x08, 1
    addi t0, zero, 0x41
    sb   t0, 0(s0)
    addi s2, zero, 4
    poll 0x08, 2
    lw   t0, 0x04(s0)      /* consume exactly one byte */
    addi t1, zero, 0x5a
    bne  t0, t1, .Lfail

    addi s2, zero, 5
    addi t0, zero, 0x123
    sw   t0, 0x10(s0)
    sb   t1, 0x11(s0)      /* replace lane 1, GPIO now 0x5a23 */
    lw   t0, 0x14(s0)
    addi t1, zero, 0x35
    bne  t0, t1, .Lfail
    addi t0, zero, 3
    sw   t0, 0x24(s0)
    addi s3, zero, 1
    sw   s3, 0x20(s0)

    addi s2, zero, 6
    addi t0, zero, 64
    sw   t0, 0x34(s0)
    sw   s3, 0x30(s0)
    poll 0x3c, 1
    lw   t0, 0x38(s0)
    andi t1, t0, -64
    bne  t1, zero, .Lfail
    sw   zero, 0x30(s0)
    sw   s3, 0x3c(s0)      /* W1C after disabling the timer */
    poll 0x3c, 1, beq

#if FULL
    addi s2, zero, 7
    addi t0, zero, 0xa6
    sw   t0, 0x40(s0)
    poll 0x44, 1
    lw   t0, 0x48(s0)
    addi t1, zero, 0x3c
    bne  t0, t1, .Lfail

    addi s2, zero, 8
    addi t0, zero, 0xa5
    sw   t0, 0x50(s0)
    poll 0x54, 1
    andi t1, t0, 2
    bne  t1, zero, .Lfail  /* NACK */

    addi t0, zero, 256
    sw   t0, 0x60(s0)
    addi t0, zero, 0x5a
    sw   t0, 0x64(s0)
    sw   zero, 0x60(s0)
#endif

    sw   s3, 0(s1)
stop:
    jal  zero, stop
