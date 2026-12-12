// Read a late device, then exit with the word it returned.
    .text
    .globl _start
_start:
    li   t0, LATE_WORD
    lw   a0, 0(t0)
    li   t1, TOHOST
    sw   a0, 0(t1)
1:  j    1b
