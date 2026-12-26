.option norvc
.section .text.start,"ax"
.globl _start
_start:
    lui sp, 0x80001
    addi s0, zero, 0
    addi s1, zero, 0
    call kernel
    sw a0, -512(sp)
    addi t0, zero, 1
    sw t0, -256(sp)
.globl stop
stop:
    jal zero, stop
