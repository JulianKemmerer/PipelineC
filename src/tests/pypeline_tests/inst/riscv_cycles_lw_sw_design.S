// The run-report worked example: load one, then write it to tohost.
    .data
    .word 1
    .text
    .globl _start
_start:
    lw x1, 0x100(x0)
    sw x1, 0x200(x0)
1:  j 1b
