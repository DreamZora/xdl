.option norvc
.section .text
.globl _start
_start:
    lui   x5, 0x80000
    addi  x6, x0, 5
    addi  x7, x0, 0
loop:
    add   x7, x7, x6
    addi  x6, x6, -1
    bne   x6, x0, loop
    sw    x7, 256(x5)
    lw    x28, 256(x5)
    addi  x29, x28, -14
    sw    x29, 264(x5)
stop:
    jal   x0, stop

.section .data
.globl begin_signature, end_signature
begin_signature:
    .word 0xdeadbeef, 0x55aa55aa, 0, 0xaa55aa55
end_signature:
